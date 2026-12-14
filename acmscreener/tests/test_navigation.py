import pytest
from textual.widgets import Input

from acmscreener.app import Desk
from acmscreener.views import Finder


@pytest.mark.asyncio
@pytest.mark.parametrize("width", [80, 129])
async def test_navigation(tmp_path, width):
    app = Desk(tmp_path, tmp_path / "vault", demo=True)
    async with app.run_test(size=(width, 24)) as pilot:
        await pilot.press("end")
        assert app.symbol == app.symbols()[-1]
        await pilot.press("home", "right")
        assert app.page == 1
        await pilot.press("left", "ctrl+k")
        assert isinstance(app.screen, Finder)
        await pilot.press("p", "r", "o", "f", "enter")
        assert app.screen.heading.startswith("SCREENING")
        await pilot.press("z", "z", "enter")
        assert isinstance(app.screen, Finder)
        app.screen.query_one(Input).value = "selective"
        await pilot.pause()
        await pilot.press("enter")
        assert app.profile.endswith("Selective")
        await pilot.click("#strip", offset=(5, 0))
        assert isinstance(app.screen, Finder)
        await pilot.press("escape")
        await pilot.click("#keys", offset=(4, 0))
        assert isinstance(app.screen, Finder)
        await pilot.press("escape")
        await pilot.click("#tabs", offset=(16, 0))
        assert app.page == 1
        await pilot.click("#tabs", offset=(50, 0))
        assert isinstance(app.screen, Finder)
        await pilot.press("escape", "escape")
        assert app.page == 0
