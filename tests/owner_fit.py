"""One-screen checks for the owner site's laptop layout, shared by the browser walkthroughs.

`fits` resizes the page to each laptop size (1440x900 and 1120x860 by default), waits out the
status toast (it takes its own row) and asserts that neither the document nor the `.content`
column scrolls, then restores the page's own viewport. `shoot` saves screenshots at the given
sizes the same way."""
from playwright.sync_api import expect

LAPTOPS=((1440,900),(1120,860))
SIZES=((1440,900),(1120,860),(390,844))


def _sizes_and_restore(page,sizes,check):
    before=page.viewport_size
    try:
        for width,height in sizes:
            page.set_viewport_size({'width':width,'height':height});page.wait_for_timeout(250)
            check(width,height)
    finally:
        page.set_viewport_size(before);page.wait_for_timeout(150)


def metrics(page):
    return page.evaluate("()=>{const c=document.querySelector('.content');return {doc:document.documentElement.scrollHeight,ih:innerHeight,"
                         "csh:c.scrollHeight,cch:c.clientHeight,sw:document.documentElement.scrollWidth,iw:innerWidth}}")


def fits(page,label,sizes=LAPTOPS):
    def check(width,height):
        expect(page.locator('#status')).to_have_text('',timeout=9000)
        m=metrics(page)
        assert m['doc']<=m['ih'] and m['csh']<=m['cch'] and m['sw']<=m['iw'],(label,width,height,m)
    _sizes_and_restore(page,sizes,check)


def shoot(page,out,label,sizes=SIZES):
    if out is None:return
    def check(width,height):page.screenshot(path=str(out/f'{label}-{width}x{height}.png'))
    _sizes_and_restore(page,sizes,check)
