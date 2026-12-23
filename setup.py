from pybind11.setup_helpers import Pybind11Extension
from setuptools import setup

setup(
    ext_modules=[
        Pybind11Extension(
            "app.domain._scheduling",
            ["native/scheduling.cpp"],
            depends=["native/scheduling.hpp"],
            cxx_std=17,
        ),  # Slot search uses integer UTC microseconds.
        Pybind11Extension(
            "app.domain.dates",
            ["native/calendar_time.cpp"],
            cxx_std=17,
        ),
    ],
)
