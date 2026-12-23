from pybind11.setup_helpers import Pybind11Extension
from setuptools import setup

setup(
    ext_modules=[
        Pybind11Extension(
            "app.domain._scheduling",
            ["native/scheduling.cpp"],
            depends=["native/scheduling.hpp"],
            cxx_std=17,
        ),
        Pybind11Extension(
            "app.domain._location_slots",
            ["native/location_slots.cpp"],
            depends=["native/scheduling.hpp"],
            cxx_std=17,
        ),
    ],
)
