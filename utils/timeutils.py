import datetime


def get_now(tz: datetime.tzinfo = datetime.timezone.utc):
    return datetime.datetime.now(tz)
