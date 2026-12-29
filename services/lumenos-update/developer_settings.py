"""Root settings transactions. Caller holds the shared update mutation lock.

Every mutation first calls the live-trial/busy guard. Source changes clear the
corresponding automatic-install consent before publication; failure stays Off.
"""
import json
import re

CONF = 'update.conf'
REVISION = 'UPDATE_POLICY_REVISION'
HOURS = re.compile(r'(?:[01][0-9]|2[0-3])-(?:[01][0-9]|2[0-3])\Z')
KEY = re.compile(r'[A-Z][A-Z0-9_]*\Z')


class SettingsError(ValueError):
    pass


def require(ok, message):
    if not ok: raise SettingsError(message)


def hours(value):
    require(type(value) is str and (value == '' or HOURS.fullmatch(value)),
            'install hours must be empty or HH-HH (00 through 23)')
    return value


class Automatic:
    def __init__(self, policy, store): self.policy, self.store = policy, store
    def _parse(self, raw):
        try: lines = [] if raw is None else raw.decode('utf-8').splitlines()
        except UnicodeError as exc: raise SettingsError('update config is not UTF-8') from exc
        values = {}
        for line in lines:
            text = line.strip()
            if not text or text.startswith('#'): continue
            key, sep, value = text.partition('='); key = key.strip()
            require(sep and KEY.fullmatch(key) and key not in values and '\x00' not in value,
                    'update config has an invalid or duplicate key')
            values[key] = value.strip().strip('"')
        text = values.get(REVISION, '0')
        require(re.fullmatch(r'0|[1-9][0-9]{0,15}', text), 'automatic settings revision is invalid')
        revision = self.policy.integer(int(text), 0, 'automatic settings revision')
        components = {}
        for component in self.policy.COMPONENTS:
            value = values.get(component.upper() + '_AUTO_INSTALL', '0')
            require(value in ('0', '1'), 'automatic install setting must be 0 or 1')
            window = values.get(component.upper() + '_INSTALL_HOURS', values.get('INSTALL_HOURS', ''))
            components[component] = {'auto_install': value == '1', 'install_hours': hours(window)}
        return lines, {'revision': revision, 'components': components}
    def load(self):
        with self.store._walk() as directory:
            raw = None if directory is None else self.store._read(directory, CONF, private=False)
        return self._parse(raw)[1]
    def save(self, desired, expected_revision):
        self.policy.integer(expected_revision, 0, 'expected automatic revision')
        self.policy.exact(desired, self.policy.COMPONENTS, 'automatic component settings')
        for value in desired.values():
            self.policy.exact(value, ('auto_install', 'install_hours'), 'automatic component setting')
            require(type(value['auto_install']) is bool, 'automatic install must be a boolean')
            hours(value['install_hours'])
        with self.store._walk(create=True) as directory:
            require(directory is not None, 'update settings parent is missing')
            with self.store._lock(directory):
                lines, current = self._parse(self.store._read(directory, CONF, private=False))
                require(current['revision'] == expected_revision, 'automatic settings revision conflict')
                if current['components'] == desired: return current
                revision = self.policy.integer(current['revision'] + 1, 1, 'next automatic revision')
                updates = {REVISION: str(revision)}
                for component, value in desired.items():
                    updates[component.upper() + '_AUTO_INSTALL'] = '1' if value['auto_install'] else '0'
                    updates[component.upper() + '_INSTALL_HOURS'] = value['install_hours']
                result = []
                for line in lines:
                    key = line.strip().partition('=')[0].strip()
                    if key not in updates: result.append(line)
                result += [key + '=' + value for key, value in updates.items()]
                raw = ('\n'.join(result) + '\n').encode()
                require(len(raw) <= self.policy.MAX_POLICY, 'updated config exceeds budget')
                self.store._publish(directory, raw, CONF)
                return self._parse(raw)[1]


class Settings:
    def __init__(self, policy, store, store_module, *, reserved=(), guard, invalidate, origins=lambda: {'ui':None,'os':None}):
        self.policy, self.store, self.store_module = policy, store, store_module
        self.reserved, self.guard, self.invalidate, self.origins = reserved, guard, invalidate, origins
        self.automatic = Automatic(policy, store)
    def document(self):
        snapshot = self.store.load(self.reserved, validate_dormant=False)
        developer = self.store_module.document(snapshot.policy)
        # Missing settings are revision zero; positive revisions are only stored files.
        fingerprints = {}
        for component, endpoint in zip(self.policy.COMPONENTS, snapshot.policy.endpoints):
            fingerprints[component] = None if endpoint is None else {'key':endpoint.key.fingerprint,'ca':endpoint.ca.sha256}
        return {'schema':1, 'automatic':self.automatic.load(), 'developer':developer,
                'fingerprints':fingerprints, 'installed_origin':self.origins()}
    def save_automatic(self, desired, expected_revision):
        self.guard()
        self.origins()  # Refuse corrupt existing origin metadata before changing settings.
        selected = self.store.load(self.reserved, validate_dormant=False).policy
        for component, endpoint in zip(self.policy.COMPONENTS, selected.endpoints):
            if selected.enabled and endpoint is not None:
                require(type(desired) is dict and type(desired.get(component)) is dict
                        and desired[component].get('auto_install') is False,
                        'developer channels require manual installation')
        self.automatic.save(desired, expected_revision)
        return self.document()
    def save_developer(self, desired, expected_revision):
        self.guard()
        self.origins()
        self.policy.exact(desired, ('enabled', 'components'), 'developer settings request')
        self.policy.integer(expected_revision, 0, 'expected developer revision')
        current = self.store.load(self.reserved, validate_dormant=False).policy
        require(current.revision == expected_revision, 'developer settings revision conflict')
        proposed = self.policy.parse_policy(json.dumps(dict(desired, schema=1,
                                     revision=current.revision+1)).encode(), self.reserved)
        affected = [name for name, old, new in zip(self.policy.COMPONENTS,current.endpoints,proposed.endpoints)
                    if old != new or (current.enabled != proposed.enabled and (old is not None or new is not None))]
        if affected:
            auto = self.automatic.load()
            replacement = {name:dict(row) for name,row in auto['components'].items()}
            for name in affected: replacement[name]['auto_install'] = False
            # This ordering is conservative if later publication or invalidation fails.
            self.automatic.save(replacement, auto['revision'])
            self.invalidate(tuple(affected))
        self.store.save(desired, expected_revision, self.reserved)
        return self.document()
