#!/usr/bin/env python3
"""Facade system/cloud provider regression tests (TODO-027).

Loads the staged facade library through its public C ABI and proves that every
catalog descriptor maps to a real builtin provider: available descriptors can
create an engine, unavailable descriptors carry a concrete skip reason, the
Windows system bridge delegates to a configured native bridge, and each cloud
descriptor reaches its own vendor adapter with fail-closed credentials.
"""

import ctypes
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_facade_contract as base  # noqa: E402

OK = base.OK
UNAVAILABLE = base.UNAVAILABLE
AUTH = 8
VENDORS = ("deepseek", "glm", "qwen")


class ChannelHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        self.rfile.read(length)
        if "layout_parsing" in self.path:
            payload = {"layout_details": [{"text": "cloud-ok"}]}
        else:
            payload = {"choices": [{"message": {"content": "cloud-ok"}}]}
        body = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, _format, *_args):
        pass


class FacadeChannelProvidersTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work_dir = Path(tempfile.mkdtemp(prefix="kylinocr-facade-"))
        cls.marker = cls.work_dir / "bridge-invoked.txt"
        cls.fixture = cls.work_dir / "fixture.png"
        cls.fixture.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
        cls.bridge_script = cls.work_dir / "system_bridge.py"
        cls.bridge_script.write_text(
            "import json, pathlib, sys\n"
            f"pathlib.Path({str(cls.marker)!r}).write_text(sys.argv[-1], encoding='utf-8')\n"
            "print(json.dumps({'blocks': [{'text': 'system-\\u4e2d\\u6587'}]}))\n",
            encoding="utf-8")
        os.environ["KYLIN_SYSTEM_WINDOWS_AUTO_CMD"] = (
            f'"{sys.executable}" "{cls.bridge_script}"')
        os.environ.setdefault("KYLIN_OCR_MODEL_DIR", str(base.REPO_ROOT / "core" / "local" / "models"))
        os.environ["KYLIN_TEST_CLOUD_KEY"] = "synthetic-test-credential"
        os.environ["KYLIN_OCR_CLOUD_PROFILE_JSON"] = json.dumps({
            "vendor": "deepseek",
            "endpoint": "https://example.invalid",
            "allowList": [str(cls.fixture)],
            "credentialEnvVar": "KYLIN_TEST_CLOUD_KEY",
        })
        os.environ["KYLIN_OCR_CLOUD_SOURCE_PATH"] = str(cls.fixture)
        if sys.platform == "win32":
            os.add_dll_directory(str(base.LIB_DIR))
            runtime = os.environ.get("ONNXRUNTIME_LIBDIR", "")
            if runtime and Path(runtime).is_dir():
                os.add_dll_directory(runtime)
        cls.lib = ctypes.CDLL(str(base.facade_path()))
        cls.bind()

    @classmethod
    def tearDownClass(cls):
        for path in cls.work_dir.rglob("*"):
            if path.is_file():
                path.unlink(missing_ok=True)
        cls.work_dir.rmdir()

    @classmethod
    def bind(cls):
        lib = cls.lib
        lib.kylin_ocr_catalog_count.restype = ctypes.c_int
        lib.kylin_ocr_catalog_describe.argtypes = [ctypes.c_int, ctypes.POINTER(base.Descriptor)]
        lib.kylin_ocr_catalog_describe.restype = ctypes.c_int
        lib.kylin_ocr_engine_create.argtypes = [ctypes.c_char_p, ctypes.c_char_p,
                                                ctypes.POINTER(base.Policy),
                                                ctypes.POINTER(ctypes.c_void_p)]
        lib.kylin_ocr_engine_create.restype = ctypes.c_int
        lib.kylin_ocr_engine_recognize.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
            ctypes.c_void_p, ctypes.POINTER(base.Block), ctypes.c_int,
            ctypes.POINTER(ctypes.c_int), ctypes.POINTER(base.Summary)]
        lib.kylin_ocr_engine_recognize.restype = ctypes.c_int
        lib.kylin_ocr_engine_capabilities.argtypes = [ctypes.c_void_p]
        lib.kylin_ocr_engine_capabilities.restype = ctypes.POINTER(base.Capabilities)
        lib.kylin_ocr_engine_destroy.argtypes = [ctypes.c_void_p]
        lib.kylin_ocr_engine_last_error_message.restype = ctypes.c_char_p

    def cloud_tls_skip_reason(self):
        # libkylin_cloud is optional and stays unbuilt on Linux hosts without
        # a CURL/TLS development backend (e.g. the WSL2 linux-x64 lane). The
        # catalog reports the concrete reason; cloud-specific assertions only
        # apply when the module exists, while macOS/Windows still require it.
        descriptor = base.Descriptor()
        rc = self.lib.kylin_ocr_catalog_find(b"cloud/deepseek",
                                             ctypes.byref(descriptor))
        if rc != OK or descriptor.available != 0:
            return None
        reason = descriptor.skip_reason.decode("utf-8")
        if sys.platform.startswith("linux") and reason.startswith(
                "SKIP-with-reason: libkylin_cloud not built"):
            return reason
        return None

    def set_cloud_profile(self, vendor, endpoint="https://example.invalid"):
        os.environ["KYLIN_OCR_CLOUD_PROFILE_JSON"] = json.dumps({
            "vendor": vendor,
            "endpoint": endpoint,
            "allowLoopbackHttp": endpoint.startswith("http://"),
            "allowList": [str(self.fixture)],
            "credentialEnvVar": "KYLIN_TEST_CLOUD_KEY",
        })
        os.environ["KYLIN_OCR_CLOUD_SOURCE_PATH"] = str(self.fixture)

    def create(self, descriptor_id, flags=0):
        descriptor_type, implementation = descriptor_id.split("/", 1)
        policy = base.Policy(struct_size=ctypes.sizeof(base.Policy), flags=flags,
                             max_image_bytes=0, max_image_side_px=0)
        engine = ctypes.c_void_p()
        rc = self.lib.kylin_ocr_engine_create(descriptor_type.encode(),
                                              implementation.encode(),
                                              ctypes.byref(policy),
                                              ctypes.byref(engine))
        return rc, engine

    def recognize_text(self, engine):
        rgb = (ctypes.c_uint8 * (16 * 16 * 3))()
        count = ctypes.c_int(0)
        blocks = (base.Block * 8)()
        rc = self.lib.kylin_ocr_engine_recognize(engine, rgb, 16, 16, None,
                                                 blocks, 8, ctypes.byref(count), None)
        self.assertEqual(rc, OK, self.lib.kylin_ocr_engine_last_error_message())
        return [bytes(blocks[i].text[:blocks[i].text_len]).decode("utf-8")
                for i in range(count.value)]

    def test_descriptor_provider_contract(self):
        count = self.lib.kylin_ocr_catalog_count()
        self.assertGreaterEqual(count, 10)  # v4 retired: 10 descriptors
        for index in range(count):
            descriptor = base.Descriptor()
            self.assertEqual(self.lib.kylin_ocr_catalog_describe(
                index, ctypes.byref(descriptor)), OK)
            descriptor_id = descriptor.id.decode("utf-8")
            if descriptor.available == 0:
                reason = descriptor.skip_reason.decode("utf-8")
                self.assertTrue(reason.startswith("SKIP-with-reason: "),
                                f"{descriptor_id}: {reason}")
                continue
            # TODO-037: no channel gating — every engine creates with a
            # zero-flag policy.
            flags = 0
            if descriptor.type == b"cloud":
                self.set_cloud_profile(descriptor_id.split("/", 1)[1])
            rc, engine = self.create(descriptor_id, flags)
            self.assertEqual(rc, OK,
                             f"{descriptor_id}: {self.lib.kylin_ocr_engine_last_error_message()}")
            self.assertIsNotNone(engine.value, descriptor_id)
            self.lib.kylin_ocr_engine_destroy(engine)
        unavailable = base.Descriptor()
        self.assertEqual(self.lib.kylin_ocr_catalog_find(
            b"system/apple-vision", ctypes.byref(unavailable)), OK)
        if sys.platform == "win32":
            self.assertEqual(unavailable.available, 0)
            self.assertIn("SKIP-with-reason: ", unavailable.skip_reason.decode("utf-8"))

    def test_windows_system_bridge_recognize(self):
        if sys.platform != "win32":
            self.skipTest("Windows system bridge is host-gated")
        rc, engine = self.create("system/windows-auto")
        self.assertEqual(rc, OK, self.lib.kylin_ocr_engine_last_error_message())
        try:
            self.assertEqual(self.recognize_text(engine), ["system-中文"])
            self.assertTrue(self.marker.is_file(), "system bridge was not invoked")
            self.assertTrue(self.marker.read_text(encoding="utf-8").lower().endswith(".png"))
        finally:
            self.lib.kylin_ocr_engine_destroy(engine)

    def test_cloud_fail_closed_without_credentials(self):
        skip_reason = self.cloud_tls_skip_reason()
        if skip_reason:
            self.skipTest(skip_reason)
        saved = os.environ.pop("KYLIN_TEST_CLOUD_KEY")
        try:
            rc, engine = self.create("cloud/deepseek", 0)
            self.assertEqual(rc, AUTH)
            self.assertIsNone(engine.value)
        finally:
            os.environ["KYLIN_TEST_CLOUD_KEY"] = saved

    def test_cloud_vendor_dispatch_and_recognize(self):
        skip_reason = self.cloud_tls_skip_reason()
        if skip_reason:
            self.skipTest(skip_reason)
        server = ThreadingHTTPServer(("127.0.0.1", 0), ChannelHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            for vendor in VENDORS:
                with self.subTest(vendor=vendor):
                    endpoint = "http://127.0.0.1:%d/%s" % (server.server_port, vendor)
                    if vendor == "glm":
                        endpoint += "/api/paas/v4/layout_parsing"
                    else:
                        endpoint += "/chat/completions"
                    os.environ["KYLIN_OCR_CLOUD_PROFILE_JSON"] = json.dumps({
                        "vendor": vendor,
                        "endpoint": endpoint,
                        "allowLoopbackHttp": True,
                        "allowList": [str(self.fixture)],
                        "credentialEnvVar": "KYLIN_TEST_CLOUD_KEY",
                    })
                    rc, engine = self.create("cloud/" + vendor, 0)
                    self.assertEqual(rc, OK,
                                     self.lib.kylin_ocr_engine_last_error_message())
                    try:
                        self.assertEqual(self.recognize_text(engine), ["cloud-ok"])
                        capabilities = self.lib.kylin_ocr_engine_capabilities(engine)
                        self.assertEqual(capabilities.contents.has_bbox, 0)
                        self.assertEqual(capabilities.contents.has_confidence, 0)
                        self.assertEqual(capabilities.contents.is_offline, 0)
                    finally:
                        self.lib.kylin_ocr_engine_destroy(engine)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_cloud_creates_without_opt_in(self):
        skip_reason = self.cloud_tls_skip_reason()
        if skip_reason:
            self.skipTest(skip_reason)
        # TODO-037: the policy flags are advisory only — cloud engines create
        # with a zero-flag policy (credential checks still apply at create).
        rc, engine = self.create("cloud/qwen", 0)
        # No profile configured here: the provider fails on its own terms
        # (IO/CONFIG/AUTH) — the channel gate is what must stay gone.
        self.assertNotEqual(rc, base.POLICY_DENIED)
        if rc == OK:
            self.lib.kylin_ocr_engine_destroy(engine)


if __name__ == "__main__":
    unittest.main(verbosity=2)
