"""Closed sign-in windows must not break the next station or retry device writes."""
import tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,AsyncMock,patch
from applications import ExpertBrowser,ExpertWindowClosed,ProviderManager

class TargetClosedError(Exception):pass

class ExpertBrowserTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.browser=object.__new__(ExpertBrowser);self.browser.private=Path(self.tmp.name)
        self.old_context=Mock();self.old_context.close=AsyncMock();self.old_context.new_page=AsyncMock()
        self.old_page=Mock();self.old_page.is_closed.return_value=False;self.old_page.bring_to_front=AsyncMock()
        self.old_runtime=Mock();self.old_runtime.stop=AsyncMock()
        self.browser.context=self.old_context;self.browser.page=self.old_page;self.browser.runtime=self.old_runtime
        self.page=Mock();self.page.goto=AsyncMock();self.page.bring_to_front=AsyncMock();self.page.is_closed.return_value=False
        self.context=Mock();self.context.pages=[self.page];self.context.close=AsyncMock()
        self.runtime=Mock();self.runtime.chromium.launch_persistent_context=AsyncMock(return_value=self.context);self.runtime.stop=AsyncMock()
        manager=Mock();manager.start=AsyncMock(return_value=self.runtime)
        self.start=patch('playwright.async_api.async_playwright',return_value=manager).start();self.addCleanup(patch.stopall)
    async def test_closed_context_reopens_same_persistent_profile(self):
        self.old_page.bring_to_front.side_effect=TargetClosedError('closed')
        await self.browser.open()
        self.old_context.close.assert_awaited_once();self.old_runtime.stop.assert_awaited_once()
        self.assertIs(self.browser.context,self.context)
        self.assertEqual(self.runtime.chromium.launch_persistent_context.await_args.args[0],str(self.browser.private/'profile'))
        self.assertEqual(self.page.goto.await_args.args[0],'https://alice.yandex.ru/?model=alice-agents-expert')
    async def test_closed_tab_creates_page_without_restarting_live_context(self):
        self.old_page.is_closed.return_value=True;self.old_context.new_page.return_value=self.page
        await self.browser.open()
        self.old_context.new_page.assert_awaited_once();self.page.goto.assert_awaited_once();self.page.bring_to_front.assert_awaited_once()
        self.start.assert_not_called();self.old_runtime.stop.assert_not_awaited()
    async def test_context_close_event_does_not_clear_newer_context(self):
        self.browser.context=None
        await self.browser.open();callback=self.context.on.call_args.args[1]
        newer=Mock();self.browser.context=newer;callback(self.context);self.assertIs(self.browser.context,newer)
        self.browser.context=self.context;callback(self.context)
        self.assertIsNone(self.browser.context);self.assertIsNone(self.browser.page)
        self.assertIs(self.browser.runtime,self.runtime)
    async def test_capture_closed_window_has_actionable_error_and_cleanup(self):
        self.browser.capture_current=AsyncMock(side_effect=TargetClosedError('closed'))
        with self.assertRaisesRegex(ExpertWindowClosed,'Повторите'):await self.browser.capture()
        self.assertIsNone(self.browser.context);self.assertIsNone(self.browser.page);self.assertIsNone(self.browser.runtime)
        self.old_runtime.stop.assert_awaited_once()
    async def test_unrelated_error_is_not_retried_or_discarded(self):
        self.old_page.bring_to_front.side_effect=RuntimeError('unrelated')
        with self.assertRaisesRegex(RuntimeError,'unrelated'):await self.browser.open()
        self.start.assert_not_called();self.old_context.close.assert_not_awaited()
    async def test_close_clears_refs_and_stops_runtime_even_if_context_close_fails(self):
        self.old_context.close.side_effect=RuntimeError('cleanup failed')
        with self.assertRaises(RuntimeError):await self.browser.close()
        self.old_runtime.stop.assert_awaited_once();self.assertIsNone(self.browser.context);self.assertIsNone(self.browser.runtime);self.assertIsNone(self.browser.page)
    async def test_user_closing_new_window_during_navigation_is_reported(self):
        self.browser.context=None;self.page.goto.side_effect=TargetClosedError('closed')
        with self.assertRaisesRegex(ExpertWindowClosed,'Окно входа'):await self.browser.open()
        self.context.close.assert_awaited_once();self.runtime.stop.assert_awaited_once();self.assertIsNone(self.browser.context)

class ExpertSignInTests(unittest.TestCase):
    def test_closed_capture_stops_login_instead_of_waiting_fifteen_minutes(self):
        manager=ProviderManager(SimpleNamespace(private=Path('.')));manager.browser=Mock()
        with patch.object(manager,'expert_check',side_effect=ExpertWindowClosed('closed')),patch('applications.time.sleep') as sleep:
            with self.assertRaises(ExpertWindowClosed):manager.expert_open('192.168.1.20')
            sleep.assert_not_called()
    def test_closed_capture_prevents_any_device_installation(self):
        manager=ProviderManager(Mock());manager.browser=Mock();manager.sessions['192.168.1.20']={'status':'authorized','account':'fixture'}
        manager.browser.submit.return_value.result.side_effect=ExpertWindowClosed('closed')
        with patch('applications.ensure_bridge') as install,patch('applications.Device') as device:
            with self.assertRaises(ExpertWindowClosed):manager.expert_install('192.168.1.20')
            install.assert_not_called();device.assert_not_called()

if __name__=='__main__':unittest.main()
