"""send_task outside a worker must not subscribe the result pubsub (API 120 s freezes, 2026-12)."""
from unittest import mock

from celery.backends.redis import RedisBackend

from workers.celery_app import celery_app


def test_on_task_call_does_not_subscribe():
    backend = celery_app.backend
    assert isinstance(backend, RedisBackend)
    with mock.patch.object(type(backend), "result_consumer", create=True) as consumer:
        backend.on_task_call(producer=None, task_id="t-1")
    consumer.consume_from.assert_not_called()


def test_send_task_does_not_touch_the_result_consumer():
    backend = celery_app.backend
    consumer = mock.Mock()
    producer = mock.MagicMock()
    with mock.patch.object(backend, "result_consumer", consumer), \
            mock.patch.object(celery_app, "producer_or_acquire") as acquire, \
            mock.patch.object(celery_app.amqp, "send_task_message") as send:
        acquire.return_value.__enter__.return_value = producer
        celery_app.send_task("workers.engines.dispatch_tasks.tick", queue="q")
    send.assert_called_once()
    consumer.consume_from.assert_not_called()


def test_get_still_subscribes_on_demand():
    """AsyncResult.get() registers the pending result, which subscribes it then."""
    backend = celery_app.backend
    consumer = mock.Mock()
    with mock.patch.object(backend, "result_consumer", consumer):
        backend._add_pending_result("t-2", mock.Mock(id="t-2"))
    consumer.consume_from.assert_called_once_with("t-2")
    backend._pending_results[0].pop("t-2", None)
