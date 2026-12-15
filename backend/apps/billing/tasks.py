from celery import shared_task


@shared_task(acks_late=True, reject_on_worker_lost=True, soft_time_limit=45, time_limit=50)
def drain_local_billing_deliveries():
    from .delivery import local_secret, process_one

    secret = local_secret()
    if not secret:
        return 0
    count = 0
    while count < 100 and local_secret() == secret and process_one(secret=secret):
        count += 1
    return count
