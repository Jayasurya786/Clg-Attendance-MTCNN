from redis import Redis
from rq import Worker, Queue, Connection
from services.config import load_settings
import os


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SETTINGS = load_settings(BASE_DIR)

listen = [SETTINGS['TRAINING_QUEUE_NAME'], SETTINGS['REPORT_QUEUE_NAME']]
redis_conn = Redis.from_url(SETTINGS['REDIS_URL'])


if __name__ == '__main__':
    with Connection(redis_conn):
        worker = Worker([Queue(name) for name in listen])
        worker.work()
