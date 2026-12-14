"""
The pinned google-colab-cli internals the colab engine uses (spec 0026 §4.4): the
classes, methods and signatures of colab_cli.client and colab_cli.runtime. The CLI is
installed in the worker-remote image only (requirements-colab.txt): elsewhere this
module is skipped. A new version of the CLI must pass it before its pin moves.
"""

import inspect
from importlib import metadata

import pytest

client = pytest.importorskip("colab_cli.client")
runtime = pytest.importorskip("colab_cli.runtime")


def test_the_pinned_version_is_installed():
    assert metadata.version("google-colab-cli") == "0.8.1"


def _params(func):
    return list(inspect.signature(func).parameters)


def test_client_surface():
    assert _params(client.Client.__init__)[:6] == ["self", "env", "session", "logger", "use_public_api",
                                                   "settings_store"]
    assert _params(client.Client.assign) == ["self", "notebook_hash", "variant", "accelerator", "shape"]
    assert _params(client.Client._get_assignment) == ["self", "notebook_hash", "variant", "accelerator", "shape"]
    assert _params(client.Client.unassign) == ["self", "endpoint"]
    assert _params(client.Client.list_assignments) == ["self"]
    assert _params(client.Client.get_consumption_user_info) == ["self"]
    assert client.Prod().domain == "https://colab.research.google.com"
    assert {"T4", "L4"} <= {a.value for a in client.Accelerator}
    assert client.Variant.GPU.value == "GPU" and client.Shape.STANDARD.value == 0
    for model, fields in ((client.PostAssignmentResponse, {"endpoint", "runtime_proxy_info"}),
                          (client.Assignment, {"endpoint", "runtime_proxy_info"}),
                          (client.ListedAssignment, {"endpoint", "runtime_proxy_info"}),
                          (client.RuntimeProxyInfo, {"token", "token_expires_in_seconds", "url"})):
        assert fields <= set(model.model_fields)
    assert issubclass(client.TooManyAssignmentsError, Exception)
    assert hasattr(client.ColabRequestError("m", None, None), "response")


def test_consumption_surface():
    from colab_cli.consumption import ConsumptionUserInfo
    assert {"paid_compute_units_balance", "consumption_rate_hourly", "assignments_count"} <= set(
        ConsumptionUserInfo.model_fields)


def test_runtime_surface():
    params = _params(runtime.ColabRuntime.__init__)
    assert params[:8] == ["self", "url", "token", "session_name", "history", "kernel_id", "session_id",
                          "on_kernel_started"]
    assert {"code", "output_hook", "timeout"} <= set(_params(runtime.ColabRuntime.execute_code))
    assert _params(runtime.ColabRuntime.stop) == ["self", "shutdown_kernel"]
    assert isinstance(runtime.ColabRuntime.kernel_client, property)


def test_the_cli_entry_point_and_adc_flag_exist():
    from colab_cli import auth, cli
    assert auth.AuthProvider.ADC.value == "adc" and callable(cli.main)


def test_the_adapter_builds_its_client_in_memory():
    from workers.engines.adapters.colab import KernelTransport
    transport = KernelTransport({"client_id": "id", "client_secret": "secret", "refresh_token": "refresh"})
    built = transport.client()
    assert isinstance(built, client.Client) and built.settings_store is None and built.use_public_api is False
    assert built.session.credentials.refresh_token == "refresh"


def _message(msg_type, content):
    return {"header": {"msg_type": msg_type}, "parent_header": {}, "content": content}


def test_the_kernel_return_channel_round_trips_through_output_hook():
    """
    The block's result comes back as a display_data message of colab_runner.MIME_TYPE; the pinned
    jupyter_kernel_client turns it into the outputs list that ColabRuntime.execute_code returns,
    which adapters.colab._payload reads. An error message raises instead.
    """
    from jupyter_kernel_client.client import output_hook

    from workers.engines import colab_runner
    from workers.engines.adapters.colab import RemoteCellError, _payload

    outputs = []
    output_hook(outputs, _message("stream", {"name": "stderr", "text": "a warning\n"}))
    output_hook(outputs, _message("display_data", {"data": {colab_runner.MIME_TYPE: colab_runner.encode({"ok": 1})},
                                                   "metadata": {}, "transient": {}}))
    assert _payload(outputs) == {"ok": 1}

    failed = []
    output_hook(failed, _message("error", {"ename": "RuntimeError", "evalue": "INGESTIFY_NOT_LOADED",
                                           "traceback": []}))
    with pytest.raises(RemoteCellError, match="INGESTIFY_NOT_LOADED"):
        _payload(failed)
