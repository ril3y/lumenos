"""Status reads coalesce and leave service-helper capacity for owner mutations."""
import asyncio
import importlib.util
from pathlib import Path
import unittest

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('diagnostic_read_policy',ROOT/'services/lumenos-control/server/service_routes.py')
S=importlib.util.module_from_spec(spec);spec.loader.exec_module(S)


class Reads(unittest.IsolatedAsyncioTestCase):
    async def test_two_background_reads_maximum_and_identical_keys_share_work(self):
        reads=S.DiagnosticReads(lambda:1000.);release=asyncio.Event();running=peak=calls=0
        async def work():
            nonlocal running,peak,calls
            calls+=1;running+=1;peak=max(peak,running)
            try:await release.wait();return {'active':'active'}
            finally:running-=1
        tasks=[asyncio.create_task(reads.read(str(i%4),work))for i in range(12)]
        await asyncio.sleep(.02)
        self.assertEqual((calls,peak),(2,2))
        release.set();await asyncio.gather(*tasks)
        self.assertEqual((calls,peak),(4,2))

    async def test_old_read_cannot_poison_post_mutation_cache_and_results_are_isolated(self):
        reads=S.DiagnosticReads(lambda:1000.);release=asyncio.Event();started=asyncio.Event()
        async def old():started.set();await release.wait();return {'active':'old'}
        async def fresh():return {'active':'new'}
        pending=asyncio.create_task(reads.read('unit',old));await started.wait()
        reads.invalidate();value,_=await reads.read('unit',fresh);value['active']='edited by caller'
        release.set();await pending
        async def forbidden():self.fail('fresh cache was lost')
        result,_=await reads.read('unit',forbidden,True)
        self.assertEqual(result,{'active':'new'})

    async def test_one_cancelled_tab_does_not_cancel_shared_read(self):
        reads=S.DiagnosticReads(lambda:1000.);release=asyncio.Event();calls=0
        async def work():
            nonlocal calls
            calls+=1;await release.wait();return {'ok':True}
        a=asyncio.create_task(reads.read('unit',work));b=asyncio.create_task(reads.read('unit',work))
        await asyncio.sleep(.01);a.cancel()
        with self.assertRaises(asyncio.CancelledError):await a
        release.set();self.assertEqual((await b)[0],{'ok':True});self.assertEqual(calls,1)

    async def test_failed_reads_are_not_cached(self):
        reads=S.DiagnosticReads(lambda:1000.)
        async def bad():raise OSError('synthetic')
        with self.assertRaises(OSError):await reads.read('unit',bad)
        async def good():return {'ok':True}
        self.assertEqual((await reads.read('unit',good,True))[0],{'ok':True})


if __name__=='__main__':unittest.main()
