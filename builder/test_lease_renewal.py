import threading
import unittest

from lease_renewal import renew_owned


class Stop:
    def __init__(self, stop_at=3):
        self.waits=[]
        self.stop_at=stop_at

    def wait(self, delay):
        self.waits.append(delay)
        return len(self.waits) >= self.stop_at


class RenewalTests(unittest.TestCase):
    def test_lost_write_response_is_reconciled_before_retrying_both_leases(self):
        calls=[]; failed=threading.Event(); stop=Stop()
        def lease(action, domain):
            calls.append((action,domain))
            if len(calls)==1:
                raise TimeoutError('uncertain write response')
        renew_owned(stop,failed,lease,lambda:True)
        self.assertFalse(failed.is_set())
        self.assertEqual(calls,[('renew','release-android'),('check','release-android'),
            ('check','qa-isolated'),('renew','release-android'),('renew','qa-isolated')])
        self.assertEqual(stop.waits,[300,5,300])

    def test_expired_or_reassigned_lease_is_never_renewed_again(self):
        calls=[];failed=threading.Event()
        def lease(action,domain):
            calls.append((action,domain))
            raise ValueError('expired or no longer owned')
        renew_owned(Stop(10),failed,lease,lambda:True)
        self.assertTrue(failed.is_set())
        self.assertEqual(calls,[('renew','release-android'),('check','release-android')])

    def test_persistent_write_failure_stops_after_three_attempts(self):
        calls=[];failed=threading.Event();stop=Stop(10)
        def lease(action,domain):
            calls.append((action,domain))
            if action=='renew':raise TimeoutError()
        renew_owned(stop,failed,lease,lambda:False)
        self.assertTrue(failed.is_set())
        self.assertEqual(calls,[('renew','release-android'),('check','release-android')]*3)
        self.assertEqual(stop.waits,[300,5,15])

    def test_qa_ownership_must_survive_a_partial_renewal(self):
        calls=[];failed=threading.Event()
        def lease(action,domain):
            calls.append((action,domain))
            if domain=='qa-isolated':raise ValueError('qa expired')
        renew_owned(Stop(10),failed,lease,lambda:True)
        self.assertTrue(failed.is_set())
        self.assertEqual(calls,[('renew','release-android'),('renew','qa-isolated'),
            ('check','release-android'),('check','qa-isolated')])

    def test_shutdown_during_backoff_does_not_repeat_write(self):
        calls=[];failed=threading.Event()
        def lease(action,domain):
            calls.append((action,domain))
            if action=='renew':raise TimeoutError()
        renew_owned(Stop(2),failed,lease,lambda:False)
        self.assertFalse(failed.is_set())
        self.assertEqual(calls,[('renew','release-android'),('check','release-android')])


if __name__=='__main__':unittest.main()
