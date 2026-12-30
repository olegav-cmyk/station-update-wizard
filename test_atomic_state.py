import concurrent.futures,ctypes,json,os,tempfile,threading,time,unittest
from pathlib import Path
from unittest.mock import patch
import core,phone_root

class AtomicStateTests(unittest.TestCase):
    def test_transient_permission_lock_retries_and_preserves_complete_json(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'observed.json';core.save(p,{'old':True});real=os.replace;calls=[]
            def replace(a,b):
                calls.append(a)
                if len(calls)<3:raise PermissionError(13,'busy')
                return real(a,b)
            with patch('core.os.replace',side_effect=replace),patch('core.time.sleep'):
                core.save(p,{'new':True})
            self.assertEqual(json.loads(p.read_text()),{'new':True});self.assertEqual(len(calls),3);self.assertFalse(list(Path(td).glob('*.tmp')))
    def test_permanent_error_preserves_old_state_and_removes_own_temporary_file(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'state.json';core.save(p,{'old':True})
            with patch('core.os.replace',side_effect=PermissionError(13,'busy')),patch('core.time.sleep'),self.assertRaises(PermissionError):core.save(p,{'new':True})
            self.assertEqual(json.loads(p.read_text()),{'old':True});self.assertFalse(list(Path(td).glob('*.tmp')))
    def test_concurrent_writers_do_not_share_a_temporary_filename(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'state.json'
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:list(pool.map(lambda n:core.save(p,{'number':n,'complete':'x'*8000}),range(30)))
            self.assertEqual(json.loads(p.read_text())['complete'],'x'*8000);self.assertFalse(list(Path(td).glob('*.tmp')))
    @unittest.skipUnless(os.name=='nt','Windows file sharing')
    def test_real_windows_reader_lock_is_tolerated(self):
        from ctypes import wintypes
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'observed.json';core.save(p,{'old':True});k=ctypes.WinDLL('kernel32',use_last_error=True);k.CreateFileW.argtypes=[wintypes.LPCWSTR,wintypes.DWORD,wintypes.DWORD,wintypes.LPVOID,wintypes.DWORD,wintypes.DWORD,wintypes.HANDLE];k.CreateFileW.restype=wintypes.HANDLE;k.CloseHandle.argtypes=[wintypes.HANDLE]
            handle=k.CreateFileW(str(p),0x80000000,1,None,3,0,None);self.assertNotEqual(handle,wintypes.HANDLE(-1).value);errors=[]
            def write():
                try:core.save(p,{'new':True})
                except Exception as error:errors.append(error)
            thread=threading.Thread(target=write);thread.start();time.sleep(.06);self.assertTrue(thread.is_alive());k.CloseHandle(handle);thread.join(3);self.assertFalse(thread.is_alive());self.assertFalse(errors);self.assertEqual(json.loads(p.read_text()),{'new':True})
    def test_runtime_state_write_lock_preserves_request_and_never_kills_server(self):
        import root_server
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/'observed.json';lock=threading.RLock();state={'factory':''}
            with patch('root_server.save',side_effect=PermissionError(13,'busy')):
                root_server.publish_state(path,lock,state,{'last_station_request':1})
                root_server.publish_state(path,lock,state,{'factory':'factory-3'})
            self.assertEqual(state['factory'],'factory-3');self.assertEqual(state['state_save_error'],'PermissionError');self.assertFalse(path.exists())
            root_server.publish_state(path,lock,state,{'heartbeat':2})
            saved=json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(saved['factory'],'factory-3');self.assertEqual(saved['heartbeat'],2);self.assertNotIn('state_save_error',saved)
    def test_runtime_status_lock_does_not_kill_phone_root_listener(self):
        with patch('phone_root.save',side_effect=PermissionError(13,'busy')),patch('builtins.print'):
            self.assertFalse(phone_root.write_status('fixture',{},optional=True))
            with self.assertRaises(PermissionError):phone_root.write_status('fixture',{},optional=False)

if __name__=='__main__':unittest.main()
