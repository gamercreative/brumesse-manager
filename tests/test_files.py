"""Files of other programs: model files with a damaged header, and the backups of Qwen Code's settings."""
import os
import random
import stat
import struct
import tempfile
import unittest
from unittest import mock

import tests  # noqa: F401  (a temporary HOME, before hm is imported)
from hm import clients, gguf, paths

U32, STRING = 4, 8


def text(value):
    return struct.pack("<Q", len(value)) + value


def entry(key, kind, value):
    return text(key) + struct.pack("<I", kind) + value


def model(alignment=32):
    """A small but complete GGUF file with two tensors."""
    u32 = lambda n: struct.pack("<I", n)  # noqa: E731
    header = [entry(b"general.architecture", STRING, text(b"llama")), entry(b"general.alignment", U32, u32(alignment)),
              entry(b"llama.block_count", U32, u32(2)), entry(b"llama.context_length", U32, u32(4096)),
              entry(b"llama.embedding_length", U32, u32(64)), entry(b"llama.attention.head_count", U32, u32(4))]
    tensors = [text(b"blk.%d.w" % i) + struct.pack("<IQIQ", 1, 4, 0, i * 32) for i in range(2)]
    return b"GGUF" + struct.pack("<IQQ", 3, len(tensors), len(header)) + b"".join(header + tensors) + b"\0" * 200


class GgufTest(unittest.TestCase):
    def info(self, data):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "m.gguf")
            with open(path, "wb") as f:
                f.write(data)
            return gguf.info(path)

    def test_a_good_file(self):
        out = self.info(model())
        self.assertEqual((out["architecture"], out["layers"], out["context_length"], out["head_dim"]), ("llama", 2, 4096, 16))

    def test_a_damaged_header_is_an_error_and_never_raises(self):
        """One bad download must not take the whole Models page away."""
        self.assertIn("error", self.info(model(alignment=0)))
        pick, good = random.Random(1), model()
        for i in range(1500):
            data = bytearray(good)
            for _ in range(pick.randint(1, 3)):
                data[pick.randrange(4, len(data) - 200)] = pick.choice((0, 1, 4, 8, 9, 127, 255))
            with self.subTest(i):
                self.info(bytes(data))


class QwenBackupTest(unittest.TestCase):
    def test_backups_are_private_like_the_file_itself(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(paths, "QWEN_SETTINGS", os.path.join(d, "settings.json")):
            older = paths.QWEN_SETTINGS + ".bak-hm-20260101-000000"
            with open(older, "w") as f:
                f.write("{}")
            os.chmod(older, 0o644)
            clients.qwen_add("http://127.0.0.1:1/v1", "m", 4096, "a key")
            clients.qwen_add("http://127.0.0.1:1/v1", "m2", 4096, "a key")
            self.assertEqual(len(os.listdir(d)), 3)
            for name in os.listdir(d):
                self.assertEqual(stat.S_IMODE(os.stat(os.path.join(d, name)).st_mode), 0o600, name)


if __name__ == "__main__":
    unittest.main()
