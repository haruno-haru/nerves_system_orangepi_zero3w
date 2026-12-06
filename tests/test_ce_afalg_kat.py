"""Validate the native diagnostic against Linux software providers and corrupt answers."""
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


SOURCE = Path(__file__).resolve().parents[1] / 'examples/bringup/native/ce-afalg-kat.c'


@unittest.skipUnless(sys.platform == 'linux', 'Linux AF_ALG is required')
class CryptoDiagnosticTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix='zero3w-crypto-kat-')
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.work = Path(cls.temporary.name)
        cls.cc = shutil.which('cc')
        if not cls.cc:
            raise RuntimeError('A host C compiler is required')
        cls.program = cls.compile(SOURCE, 'kat')

    @classmethod
    def compile(cls, source, name):
        output = cls.work / name
        subprocess.run([cls.cc, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror',
                        str(source), '-o', str(output)], check=True, capture_output=True)
        return output

    def invoke(self, program, algorithm, suite):
        return subprocess.run([str(program), algorithm, suite], capture_output=True,
                              text=True, timeout=35)

    def test_known_answers_through_real_software_providers(self):
        for suite in ('cbc128', 'cbc256', 'ctr128', 'ctr256',
                      'ctr128-contract', 'ctr256-contract', 'sha256',
                      'sha256-abc', 'sha256-blocks', 'sha256-empty'):
            algorithm = 'sha256' if suite.startswith('sha256') else suite[:3] + '(aes)'
            with self.subTest(suite=suite):
                result = self.invoke(self.program, algorithm, suite)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('PASS ' + suite, result.stdout)

    def test_multiblock_hash_reference_is_independent(self):
        expected = hashlib.sha256(bytes((i * 73 + 19) & 255 for i in range(4096))).hexdigest()
        self.assertIn('"' + expected + '"', SOURCE.read_text())

    def test_corrupted_cipher_answer_is_rejected(self):
        text = SOURCE.read_text()
        expected = '7649abac8119b246cee98e9b12e9197d'
        self.assertEqual(text.count(expected), 1)
        bad = self.work / 'bad.c'
        bad.write_text(text.replace(expected, '8649abac8119b246cee98e9b12e9197d'))
        result = self.invoke(self.compile(bad, 'bad'), 'cbc(aes)', 'cbc128')
        self.assertEqual(result.returncode, 1)
        self.assertIn('Known-answer mismatch', result.stderr)
        self.assertIn('Expected:8649abac', result.stderr)
        self.assertIn('Actual:  7649abac', result.stderr)
        self.assertNotIn('PASS', result.stdout)

    def test_missing_provider_has_no_fallback(self):
        result = self.invoke(self.program, 'zero3w-no-such-provider', 'sha256')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('bind exact algorithm', result.stderr)
        self.assertNotIn('PASS', result.stdout)


if __name__ == '__main__':
    unittest.main()
