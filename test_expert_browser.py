"""Closed sign-in windows must not break the next station or retry device writes."""
import json,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock,Mock,patch
import browser_cdp
from applications import ExpertBrowser,ExpertWindowClosed,ProviderManager

class FakeSession:
    def __init__(self):self.alive_flag=True;self.closed=0;self.front_calls=0;self.front_error=None;self.close_error=None
    def alive(self):return self.alive_flag
    def bring_to_front(self):
        self.front_calls+=1
        if self.front_error:raise self.front_error
    def close(self):
        self.closed+=1
        if self.close_error:raise self.close_error

class ExpertBrowserTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.browser=object.__new__(ExpertBrowser);self.browser.private=Path(self.tmp.name);self.browser.session=None
        self.new=SimpleNamespace();self.launch=patch('applications.browser_cdp.launch_browser').start();self.addCleanup(patch.stopall)
    async def test_open_launches_installed_browser_with_persistent_profile(self):
        self.launch.return_value=self.new
        await self.browser.open()
        self.assertIs(self.browser.session,self.new)
        profile,url=self.launch.call_args.args
        self.assertEqual(profile,self.browser.private/'profile')
        self.assertEqual(url,'https://alice.yandex.ru/?model=alice-agents-expert')
    async def test_live_window_is_brought_to_front_without_relaunch(self):
        session=FakeSession();self.browser.session=session
        await self.browser.open()
        self.assertEqual(session.front_calls,1);self.launch.assert_not_called();self.assertEqual(session.closed,0)
    async def test_closed_window_reopens_same_persistent_profile(self):
        old=FakeSession();old.front_error=browser_cdp.TargetClosedError('closed')
        self.browser.session=old;self.launch.return_value=self.new
        await self.browser.open()
        self.assertEqual(old.closed,1);self.assertIs(self.browser.session,self.new)
        self.assertEqual(self.launch.call_args.args[0],self.browser.private/'profile')
    async def test_unrelated_error_is_not_retried_or_discarded(self):
        session=FakeSession();session.front_error=RuntimeError('unrelated');self.browser.session=session
        with self.assertRaisesRegex(RuntimeError,'unrelated'):await self.browser.open()
        self.launch.assert_not_called();self.assertEqual(session.closed,0);self.assertIs(self.browser.session,session)
    async def test_user_closing_new_window_during_start_is_reported(self):
        self.launch.side_effect=browser_cdp.TargetClosedError('closed')
        with self.assertRaisesRegex(ExpertWindowClosed,'Повторите'):await self.browser.open()
        self.assertIsNone(self.browser.session)
    async def test_capture_closed_window_has_actionable_error_and_cleanup(self):
        session=FakeSession();self.browser.session=session
        self.browser.capture_current=AsyncMock(side_effect=browser_cdp.TargetClosedError('closed'))
        with self.assertRaisesRegex(ExpertWindowClosed,'Повторите'):await self.browser.capture()
        self.assertEqual(session.closed,1);self.assertIsNone(self.browser.session)
    async def test_close_clears_refs_even_if_window_close_fails(self):
        session=FakeSession();session.close_error=RuntimeError('cleanup failed');self.browser.session=session
        with self.assertRaises(RuntimeError):await self.browser.close()
        self.assertIsNone(self.browser.session)
    async def test_capture_reads_profile_cookies_and_main_chunk_key(self):
        class Session(FakeSession):
            def user_agent(self):return 'Browser UA'
            def cookies(self):return [{'name':'Session_id','value':'abc','domain':'.yandex.ru','path':'/','secure':True,'httpOnly':True,'expires':-1}]
        session=Session();self.browser.session=session
        html='{"isLoggedIn":true,"login":"tester@example.test","icookie":"ic","yandexuid":"yu"}<script src="https://yastatic.net/main-chunk.js"></script>'
        def fetch(url,cookies,ua):
            self.assertEqual(ua,'Browser UA')
            if 'alice.yandex.ru' in url:self.assertIn('Session_id=abc',browser_cdp.cookie_header(cookies,url))
            if url.endswith('main-chunk.js'):return 200,b'const x={apiKey:"12345678-1234-1234-1234-123456789abc"};'
            return 200,html.encode()
        with patch('browser_cdp.fetch_url',side_effect=fetch):
            login,auth,result=await self.browser.capture_current()
        self.assertEqual(login,'tester@example.test');self.assertTrue(any(c['Name']=='Session_id' for c in auth['cookies']))
        self.assertIn('12345678-1234-1234-1234-123456789abc',json.dumps(result))

class BrowserCookieTests(unittest.TestCase):
    def test_cookie_header_filters_domain_path_and_secure(self):
        cookies=[{'name':'Session_id','value':'ok','domain':'.yandex.ru','path':'/','secure':True},{'name':'other','value':'no','domain':'.example.com','path':'/'},{'name':'plain','value':'no','domain':'.yandex.ru','path':'/other','secure':False},{'name':'http','value':'no','domain':'.yandex.ru','path':'/','secure':False}]
        header=browser_cdp.cookie_header(cookies,'https://alice.yandex.ru/?model=x')
        self.assertIn('Session_id=ok',header);self.assertNotIn('other',header);self.assertNotIn('plain',header);self.assertIn('http=no',header)
        self.assertNotIn('Session_id=ok',browser_cdp.cookie_header([cookies[0]],'http://alice.yandex.ru/'))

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
