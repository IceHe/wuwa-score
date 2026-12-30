"""Opt-in bounded DirectML load for NVIDIA replay comparisons, not shipped with OCR."""
from contextlib import contextmanager
import ctypes
import threading
from time import monotonic

import numpy as np


def _workload():
    import onnxruntime as ort
    from onnx import helper, TensorProto
    from wuwa_score.directml import hardware_devices

    devices = sorted(hardware_devices(), key=lambda d: int(d.device.metadata.get("DxgiHighPerformanceIndex", "999")))[:1]
    if len(devices) != 1 or devices[0].device.vendor_id != 0x10DE:
        raise RuntimeError("Use a single NVIDIA DirectML adapter")
    size, depth = 1024, 48
    nodes = [helper.make_node("MatMul", [f"x{i}", "w"], [f"x{i+1}"]) for i in range(depth)]
    nodes.append(helper.make_node("ReduceMean", [f"x{depth}"], ["mean"], keepdims=0))
    inputs = [helper.make_tensor_value_info(name, TensorProto.FLOAT, [size, size]) for name in ("x0", "w")]
    output = helper.make_tensor_value_info("mean", TensorProto.FLOAT, [])
    graph = helper.make_graph(nodes, "load", inputs, [output])
    model = helper.make_model(graph, ir_version=8, opset_imports=[helper.make_opsetid("", 13)])
    options = ort.SessionOptions()
    options.enable_mem_pattern = False
    options.intra_op_num_threads = 1
    options.add_provider_for_devices(devices, {})
    session = ort.InferenceSession(model.SerializeToString(), sess_options=options)
    session.disable_fallback()
    if session.get_providers()[0] != "DmlExecutionProvider":
        raise RuntimeError("DirectML unavailable for load generator")
    inputs = {"x0": np.ones((size, size), np.float32), "w": np.eye(size, dtype=np.float32)}
    return lambda: session.run(None, inputs)


@contextmanager
def contention():
    work = _workload()
    nv = ctypes.WinDLL("nvml.dll")
    if nv.nvmlInit_v2():
        raise RuntimeError("NVML unavailable")
    stop = threading.Event()
    fail = []
    samples = []
    report = {}
    device = ctypes.c_void_p()

    def run():
        start = last = monotonic()
        calls = 0
        try:
            while not stop.is_set():
                work()
                calls += 1
                now = monotonic()
                if now - start > 120:
                    raise TimeoutError("GPU workload exceeded 120 seconds")
                if now - last >= .25:
                    rates = (ctypes.c_uint * 2)()
                    if nv.nvmlDeviceGetUtilizationRates(device, ctypes.byref(rates)):
                        raise RuntimeError("GPU utilization unavailable")
                    if now - start >= 1:
                        samples.append(rates[0])
                    last = now
            report.update(jobs=calls, samples=len(samples), gpu_mean=round(float(np.mean(samples)), 1),
                          gpu_median=float(np.median(samples)))
        except Exception as exc:
            fail.append(exc)
            stop.set()

    worker = threading.Thread(target=run, daemon=True)
    try:
        count = ctypes.c_uint()
        if nv.nvmlDeviceGetCount_v2(ctypes.byref(count)) or count.value != 1:
            raise RuntimeError("Require one physical NVIDIA card")
        if nv.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(device)):
            raise RuntimeError("No NVML adapter")
        worker.start()
        if stop.wait(1.5):
            raise fail[0]
        yield report
    finally:
        stop.set()
        if worker.ident is not None:
            worker.join()
        nv.nvmlShutdown()
    if fail:
        raise fail[0]
