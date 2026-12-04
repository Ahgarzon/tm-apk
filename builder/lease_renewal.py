"""Recover a transient renewal only while every original lease is still valid."""


def renew_owned(stop, failed, lease, qa_owned, period=300, retry_delays=(5, 15)):
    while not stop.wait(period):
        for attempt in range(len(retry_delays) + 1):
            domains = ['release-android'] + (['qa-isolated'] if qa_owned() else [])
            try:
                for domain in domains:
                    lease('renew', domain)
                break
            except Exception:
                # A failed write can have succeeded remotely. Read ownership
                # before any repeat; never acquire again or extend a stale lease.
                try:
                    for domain in domains:
                        lease('check', domain)
                except Exception:
                    failed.set()
                    return
                if attempt == len(retry_delays):
                    failed.set()
                    return
                if stop.wait(retry_delays[attempt]):
                    return
