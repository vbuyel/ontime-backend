from pybind11.setup_helpers import Pybind11Extension
from setuptools import setup

adapters = [
    Pybind11Extension(
        "app.adapters._calendar_feed",
        ["native/calendar_feed.cpp"],
        cxx_std=17,
    ),
]

setup(
    ext_modules=adapters
    + [
        Pybind11Extension(
            "app.domain._scheduling",
            ["native/scheduling.cpp"],
            depends=["native/scheduling.hpp"],
            cxx_std=17,
        ),
    ],
)
