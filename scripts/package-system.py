#!/usr/bin/env python3
"""Assemble a generic source-built installer bundle. No device-specific data."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil

REPO = Path(__file__).resolve().parents[1]
# The A/B slot set (image/ab/build-release-slot.py) is packaged under image/ so that the
# archive's release-manifest.json pins every byte of it (and of its build receipt).
SLOT_FILES = ('Image', 'imx8mm-mirror.dtb', 'initrd', 'root.img')
SLOT_DIR = 'image/ab-slot'
SLOT_RECEIPT = 'image/ab-slot-build.json'
EXTERNAL = 'image/external-ab-slot.json'
AB_TOOLS = 'tools/ab-1'   # image/ab/host-tools.py closure: prepare-userdata + its pinned inputs


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def check_slot(slot, receipt, image):
    """Structure only (make-candidate.py binds the slot to the build): exactly slot.json and the
    four slot files, all regular, matching slot.json, and the receipt naming this slot.json and
    this image's rootfs."""
    slot, receipt = Path(slot), Path(receipt)
    present = sorted(p.name for p in slot.iterdir())
    if present != sorted(SLOT_FILES + ('slot.json',)):
        raise ValueError('A/B slot directory must hold exactly slot.json and %s' % ', '.join(SLOT_FILES))
    for path in [receipt, *(slot / n for n in present)]:
        if path.is_symlink() or not path.is_file():
            raise ValueError('A/B slot file is not a regular file: ' + path.name)
    slot_raw = (slot / 'slot.json').read_bytes()
    files = json.loads(slot_raw).get('files') or {}
    for name in SLOT_FILES:
        row = files.get(name) or {}
        if (row.get('bytes'), row.get('sha256')) != ((slot / name).stat().st_size, digest(slot / name)):
            raise ValueError('A/B slot file %s does not match slot.json' % name)
    data = json.loads(receipt.read_text())
    layout = json.loads((image / 'rootfs-layout.json').read_text())
    if (data.get('slot_json') != {'bytes': len(slot_raw), 'sha256': hashlib.sha256(slot_raw).hexdigest()}
            or (data.get('rootfs') or {}).get('sha256') != layout.get('sha256')):
        raise ValueError('ab-slot-build.json does not name this slot.json and rootfs')


def package(kernel, image, output, slot=None, slot_receipt=None, installer_format=1, repository=None, tag=None):
    if type(installer_format) is not int or installer_format not in (1, 2):
        raise ValueError("unsupported installer format")
    external = None
    if installer_format == 2:
        if slot is None or slot_receipt is None:
            raise ValueError("format 2 requires a full fresh A/B slot")
        spec = importlib.util.spec_from_file_location("candidate_format", REPO / "image/candidate-format.py")
        fmt = importlib.util.module_from_spec(spec); spec.loader.exec_module(fmt)
        external = fmt.create(slot, slot_receipt, repository, tag)
    kman = json.loads((kernel / 'kernel-build.json').read_text())
    components = json.loads((image / 'build-components.json').read_text())
    if kman.get('state') != 'compiled-and-offline-checked' or components.get('kernel_release') != kman.get('kernelrelease'):
        raise ValueError('source kernel/image release mismatch')
    if not kman.get('artifacts'):
        raise ValueError('missing source kernel artifact evidence')
    for name, want in kman['artifacts'].items():
        path = kernel / name
        if Path(name).is_absolute() or '..' in Path(name).parts or path.is_symlink() or not path.resolve().is_relative_to(kernel.resolve()) or digest(path) != want:
            raise ValueError('source kernel artifact mismatch: ' + name)
    boot = {p['name']: p['sha256'] for p in components['boot_components']}
    for name in ('Image', 'imx8mm-mirror.dtb'):
        if boot.get(name) != digest(kernel / name):
            raise ValueError('image boot components differ from source kernel')
    # Verify every declared generic image artifact, not only neighboring filenames.
    declared = json.loads((image / 'artifact-manifest.json').read_text())['artifacts']
    names = [entry['name'] for entry in declared]
    if len(names) != len(set(names)) or not {'mirror-rootfs.img.xz', 'mirror-boot.img', 'build-components.json', 'image-gpu-packages.json', 'gc520-component.json', 'gc520-static-dependencies.json', 'image-gc520-packages.json', 'gc520-tests-0.1.0.tar.xz', 'mesa-component.json', 'mesa-static-dependencies.json', 'web-component.json', 'image-web-packages.json', 'rootfs-layout.json'} <= set(names):
        raise ValueError('missing/duplicate required image artifact records')
    for entry in declared:
        if Path(entry['name']).name != entry['name'] or (image / entry['name']).is_symlink() or digest(image / entry['name']) != entry['sha256']:
            raise ValueError('image artifact hash/name mismatch')
    if 'image-hardware-acceptance-packages.json' not in names:
        raise ValueError('hardware acceptance package artifact missing')
    spec = importlib.util.spec_from_file_location('release_hardware_acceptance', REPO / 'image/hardware-acceptance-policy.py')
    hardware_policy = importlib.util.module_from_spec(spec); spec.loader.exec_module(hardware_policy)
    hardware_packages = json.loads((image / 'image-hardware-acceptance-packages.json').read_text())
    hardware_policy.validate_packages(hardware_packages)
    if components.get('hardware_acceptance_packages') != hardware_packages:
        raise ValueError('hardware acceptance package/producer receipt mismatch')
    hardware_policy.validate_fixture_records(components.get('files'))
    # A pre-integration image must not acquire a Mesa claim from a new source lock.
    spec = importlib.util.spec_from_file_location('release_mesa_policy', REPO / 'image/prepare-mesa.py')
    mesa = importlib.util.module_from_spec(spec); spec.loader.exec_module(mesa)
    lock = json.loads((REPO / 'build/locks/mesa.json').read_text())
    component = json.loads((image / 'mesa-component.json').read_text())
    if components.get('mesa') != component:
        raise ValueError('image Mesa receipt/producer policy mismatch')
    mesa.validate_receipt(component,lock)
    spec = importlib.util.spec_from_file_location('release_dependency_policy', REPO / 'image/audit-mesa-dependencies.py')
    dependency = importlib.util.module_from_spec(spec); spec.loader.exec_module(dependency)
    report = json.loads((image / 'mesa-static-dependencies.json').read_text())
    if components.get('mesa_static_dependencies') != report:
        raise ValueError('image static dependency receipt mismatch')
    dependency.validate_report(report, component)
    spec = importlib.util.spec_from_file_location('release_web_policy', REPO / 'image/prepare-web-kiosk.py')
    web_policy = importlib.util.module_from_spec(spec); spec.loader.exec_module(web_policy)
    web = json.loads((image / 'web-component.json').read_text())
    web_policy.validate_receipt(web)
    web_packages = json.loads((image / 'image-web-packages.json').read_text())
    web_policy.validate_packages(web_packages)
    if components.get('web') != web or components.get('web_packages') != web_packages:
        raise ValueError('image web kiosk receipt mismatch')
    for record in web['files'].values():
        if digest(REPO / record['source']) != record['sha256']:
            raise ValueError('web image/source bundle mismatch: ' + record['source'])
    spec = importlib.util.spec_from_file_location('release_gc520_audit', REPO / 'image/audit-gc520-dependencies.py')
    gc520_policy = importlib.util.module_from_spec(spec); spec.loader.exec_module(gc520_policy)
    gc520 = json.loads((image / 'gc520-component.json').read_text())
    gc520_report = json.loads((image / 'gc520-static-dependencies.json').read_text())
    gc520_packages = json.loads((image / 'image-gc520-packages.json').read_text())
    if components.get('gc520') != gc520 or components.get('gc520_static_dependencies') != gc520_report or components.get('gc520_packages') != gc520_packages:
        raise ValueError('image GC520 receipt/report mismatch')
    gc520_policy.P.validate_receipt(gc520)
    gc520_policy.P.validate_packages(gc520_packages)
    gc520_policy.validate_report(gc520_report, gc520)
    if (slot is None) != (slot_receipt is None):
        raise ValueError('--ab-slot and --ab-slot-receipt go together')
    if slot is not None:
        check_slot(slot, slot_receipt, image)
    output.mkdir(parents=True, exist_ok=False)
    for source, subdir in ((kernel, 'kernel'), (image, 'image')):
        dest = output / subdir; dest.mkdir()
        for path in sorted(source.iterdir()):
            if path.is_file() and not path.is_symlink():
                shutil.copy2(path, dest / path.name)
        if source == kernel:
            shutil.copytree(kernel / 'LICENSES', dest / 'LICENSES')
    if slot is not None:
        if installer_format == 1:
            (output / SLOT_DIR).mkdir()
            for name in ('slot.json', *SLOT_FILES):
                shutil.copyfile(Path(slot) / name, output / SLOT_DIR / name)
        else:
            (output / EXTERNAL).write_bytes(external)
        shutil.copyfile(slot_receipt, output / SLOT_RECEIPT)
        # The ab-1 installer's executable host tools travel with the slot, pinned by this archive's manifest.
        spec = importlib.util.spec_from_file_location('ab_host_tools', REPO / 'image/ab/host-tools.py')
        host_tools = importlib.util.module_from_spec(spec); spec.loader.exec_module(host_tools)
        host_tools.build(output / AB_TOOLS)
        host_tools.verify(output / AB_TOOLS)
    # Public source/install tools only. Never include SDP/stock signed binaries,
    # real captures, extracted payloads, .git, prebuilt/ or operator work dirs.
    tools = output / 'tools'; tools.mkdir(exist_ok=True)   # tools/ab-1 may already be there
    for name in ('image/flash-mirror.py', 'image/flash-mirror.sh', 'scripts/amp/install-amp-firmware.py',
                 'scripts/amp/extract-amp-profile.py', 'scripts/amp/aarch64_dsp_consumer.py', 'scripts/amp/vendor/vmlinux_to_elf_kallsyms.py',
                 'scripts/amp/vendor/PROVENANCE.txt', 'profiles/mirror-v1.1-tas5806.json'):
        dest = tools / name; dest.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(REPO / name, dest)
    source = output / 'source'; source.mkdir()
    source_lock = json.loads((REPO / 'build/locks/kernel-sources.json').read_text())
    # Explicit known source inputs, never an operator's untracked directory tree.
    for name in [*source_lock['inputs'], 'build/locks/kernel-sources.json',
                 'build/locks/userspace.json', 'build/locks/lumenos-ui.json', 'build/locks/mesa.json',
                 'image/required-gc520-packages.txt', *gc520['source_files'],
                 'image/required-web-packages.txt', 'image/required-hardware-acceptance-packages.txt',
                 'image/hardware-acceptance-policy.py', 'image/check-image-profile.py',
                 *hardware_policy.fixture_source_files(),
                 'kernel/DSP-STATUS.md', 'tests/test_amp_programming.py',
                 'rootfs/overlay/etc/modprobe.d/lumenos-caam.conf',
                 'rootfs/overlay/etc/wireplumber/wireplumber.conf.d/51-lumenos-tas5806.conf',
                 'rootfs/overlay/usr/local/sbin/mirror-firstboot', 'tests/test_host_composition.py',
                 'tests/amp_programming_harness.py', 'tests/fixtures/tas5805m.post-series.c',
                 'tests/fixtures/tas5805m.PROVENANCE.md',
                 *{item['source'] for item in web['files'].values()}, 'LICENSE', 'NOTICE']:
        dest = source / name; dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / name, dest)
    builder_inventory = Path('/usr/share/lumenos-builder-packages.tsv')
    if builder_inventory.is_file():
        shutil.copyfile(builder_inventory, output / 'builder-packages.tsv')
    manifest = {'schema': installer_format, 'profile': kman['profile'], 'kernelrelease': kman['kernelrelease'],
                'scope': 'generic source-built inputs; boot image requires actual GPT/settings personalization',
                'per_unit_firmware_shipped': False, 'hardware_qualified': False,
                'byte_reproducibility': 'requires successful two-clean-build comparison',
                'files': {str(p.relative_to(output)): digest(p) for p in sorted(output.rglob('*')) if p.is_file()}}
    (output / 'release-manifest.json').write_text(json.dumps(manifest, sort_keys=True, indent=2) + '\n')
    (output / 'SHA256SUMS').write_text(''.join(f'{digest(p)}  {p.relative_to(output)}\n'
        for p in sorted(output.rglob('*')) if p.is_file() and p.name != 'SHA256SUMS'))
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('kernel', 'image', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--ab-slot', type=Path, help='A/B slot directory, packaged as ' + SLOT_DIR)
    parser.add_argument('--ab-slot-receipt', type=Path, help='its ab-slot-build.json, packaged as ' + SLOT_RECEIPT)
    parser.add_argument('--installer-format', type=int, choices=(1, 2), default=1)
    parser.add_argument('--repository')
    parser.add_argument('--tag')
    args = parser.parse_args()
    package(args.kernel, args.image, args.output, args.ab_slot, args.ab_slot_receipt, args.installer_format, args.repository, args.tag)
    print('PASS generic release bundle assembled; personalization/hardware qualification still required')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError) as error:
        raise SystemExit('REFUSED: ' + str(error))
