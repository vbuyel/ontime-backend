from pybind11.setup_helpers import Pybind11Extension
from setuptools import setup

setup(
    ext_modules=[
        Pybind11Extension(
            "app.domain._appointment_text",
            ["native/appointment_text.cpp"],
            cxx_std=17,
        ),
        Pybind11Extension(
            "app.domain._scheduling",
            ["native/scheduling.cpp"],
            depends=["native/scheduling.hpp"],
            cxx_std=17,
        ),
    ],
)
