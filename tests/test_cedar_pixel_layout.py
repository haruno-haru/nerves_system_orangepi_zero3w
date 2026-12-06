"""Check diagnostic NV12 serialization without any codec library or device."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

HEADER = Path(__file__).resolve().parents[1] / 'examples/bringup/native/cedar-pixel-layout.h'


class CedarPixelLayoutTest(unittest.TestCase):
    def test_chroma_order_padding_and_invalid_layout(self):
        compiler = shutil.which('cc')
        self.assertIsNotNone(compiler, 'A host C compiler is required')
        source = '#include ' + json.dumps(str(HEADER)) + '\n' + r'''
#include <assert.h>
#include <string.h>
int main(void)
{
    const unsigned char uv[] = {
        1, 101, 2, 102, 3, 103, 4, 104, 0xee, 0xee, 0xee, 0xee,
        5, 105, 6, 106, 7, 107, 8, 108, 0xee, 0xee, 0xee, 0xee
    };
    const unsigned char expected[] = {
        1, 2, 3, 4, 5, 6, 7, 8, 101, 102, 103, 104, 105, 106, 107, 108
    };
    unsigned char actual[sizeof(expected)] = {0};
    FILE *output = tmpfile();
    assert(output);
    assert(cedar_write_nv12_chroma(output, uv, 12, 8, 4) == 0);
    assert(ftell(output) == sizeof(expected));
    rewind(output);
    assert(fread(actual, 1, sizeof(actual), output) == sizeof(actual));
    assert(memcmp(actual, expected, sizeof(actual)) == 0);
    assert(fgetc(output) == EOF);
    assert(cedar_write_nv12_chroma(output, uv, 7, 8, 4) == -1);
    assert(cedar_write_nv12_chroma(output, uv, 12, 7, 4) == -1);
    assert(cedar_write_nv12_chroma(output, uv, 12, 8, 3) == -1);
    assert(cedar_write_nv12_chroma(output, uv, 12, 0, 4) == -1);
    assert(ftell(output) == sizeof(expected));
    assert(fclose(output) == 0);
    return 0;
}
'''
        with tempfile.TemporaryDirectory(prefix='cedar-layout-') as directory:
            path = Path(directory)
            (path / 'test.c').write_text(source)
            subprocess.run([compiler, '-std=c11', '-Wall', '-Wextra', '-Werror',
                            str(path / 'test.c'), '-o', str(path / 'test')], check=True)
            subprocess.run([str(path / 'test')], check=True)


if __name__ == '__main__':
    unittest.main()
