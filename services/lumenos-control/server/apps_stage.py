"""The one live browser-stage run: an app's admitted clip and poster, held for the kiosk page.

Full-screen app video is played by the kiosk page itself, muted, under the platform card; its
sound is an ordinary app audio run. This module holds the bytes of the single run whose card is
on the display now and answers the kiosk socket's two fixed reads. Nothing here starts anything:
a run exists only because the owner action route (apps_routes.py) loaded digest-checked bytes
and published that run's card. The bytes are served only while that exact card revision is still
the display's (so a clear, a Stop, a retirement by another card, expiry or a newer run all end
it), and no request names an app, a media id or a path.
"""
CARD_ID = 'playing'
CLIP_MAX = 8 * 1024 * 1024       # what the kiosk web proxy forwards; a larger clip is not staged
POSTER_MAX = 2 * 1024 * 1024     # a still; admission already keeps posters far smaller
POSTER_TYPES = ('image/webp', 'image/jpeg')
# How long a stage card waits for the renderer's receipt (a sound card keeps indicator.CARD_WAIT_S,
# 3 s). The page sends it only after the picture is painted, which can take one display poll (1 s)
# + the clip load timeout (1.5 s) + the poster load timeout (1.5 s) + a paint: 4 s and a little,
# so 6 s. It stays inside the helper's prepared-action lifetime (apps_store.PREPARE_TTL_S, 10 s).
CARD_WAIT_S = 6


def hold(control, publisher, revision, seconds, clip, poster=None, poster_type=None, *, without_card=False):
    """Make this the single live stage run (replacing any other)."""
    control.app_stage = {'publisher': publisher, 'id': CARD_ID, 'revision': revision, 'seconds': seconds,
                         'without_card': without_card, 'clip': clip, 'poster': poster, 'poster_type': poster_type}


def drop(control, publisher=None, revision=None):
    """Forget the run: any run, or only the named publisher's (and only that card revision)."""
    run = getattr(control, 'app_stage', None)
    if run is not None and publisher in (None, run['publisher']) and revision in (None, run['revision']):
        control.app_stage = None


def live(control):
    """The held run while its card is still the display's with the stored revision, else None
    (and the bytes are released)."""
    run = getattr(control, 'app_stage', None)
    if run is None:
        return None
    control.expire()
    row = control.messages.get((run['publisher'], run['id']))
    if row is None or row['revision'] != run['revision'] or row['message'].get('placement') != 'stage':
        control.app_stage = None
        return None
    return run


def holds(control, publisher, revision):
    """This exact run is the live one."""
    run = live(control)
    return run is not None and (run['publisher'], run['revision']) == (publisher, revision)


def feed(control):
    """What the kiosk display feed says about the stage: the live run's identity, or None."""
    run = live(control)
    if run is None:
        return None
    value = {k: run[k] for k in ('publisher', 'id', 'revision', 'seconds')}
    if run.get('without_card') is True:
        value['without_card'] = True
    return value


def install_kiosk(app, control, *, web, need):
    """GET /stage/clip and /stage/poster on the kiosk socket (peer uid checked by its middleware)."""
    def reply(request, part):
        need(not request.query_string, 400, 'stage_query_refused')
        run = live(control)
        need(run is not None and run[part] is not None, 404, 'stage_not_live')
        kind = 'video/mp4' if part == 'clip' else run['poster_type']
        return web.Response(body=run[part], headers={'Content-Type': kind, 'Cache-Control': 'no-store'})

    async def clip(request):
        return reply(request, 'clip')

    async def poster(request):
        return reply(request, 'poster')

    app.router.add_get('/stage/clip', clip)
    app.router.add_get('/stage/poster', poster)
