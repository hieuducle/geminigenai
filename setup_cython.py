from setuptools import setup
from Cython.Build import cythonize
import os

# Xóa các file .c cũ nếu có
for f in ["main.c", "license_manager.c", "geminigen_worker.c"]:
    if os.path.exists(f):
        os.remove(f)

setup(
    ext_modules=cythonize(
        ["license_manager.py", "geminigen_worker.py"],
        compiler_directives={'language_level': "3"}
    )
)
