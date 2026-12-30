"""Owner-site navigation for the browser walkthroughs: the eight sections and their sub-tabs.

Laptops show every section in the rail. Phones (<760px) show Home, Mirror, Schedule and Updates
in the bottom bar and the rest in its More sheet, so `section` opens More when the link is not
on screen. Only one set of section links is ever exposed to assistive tech at a time."""

SECTIONS=['Home','Mirror','Schedule','Privacy','Agents','Apps','Updates','System']
PHONE_BAR=['Home','Mirror','Schedule','Updates']


def section(page,name):
    """Open a section by its nav link, through the More sheet on phones."""
    if not page.get_by_role('link',name=name,exact=True).count():
        page.get_by_role('button',name='More',exact=True).click()
    page.get_by_role('link',name=name,exact=True).click()


def tab(page,name,label):
    """Open a section, then one of its sub-tabs (Schedule: Schedules, Motion; System: Services,
    SSH access, Voice, Connect)."""
    section(page,name)
    page.get_by_role('navigation',name=name+' sections').get_by_role('link',name=label,exact=True).click()
