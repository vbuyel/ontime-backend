from pybind11.setup_helpers import Pybind11Extension
from setuptools import setup

setup(
    ext_modules=[
        Pybind11Extension(
            "app.domain._analytics",
            ["native/analytics.cpp"],
            depends=["native/analytics.hpp"],
            cxx_std=17,
        ),
        Pybind11Extension(
            "app.domain._scheduling",
            ["native/scheduling.cpp"],
            depends=[
                "native/scheduling.hpp",
                "native/availability.hpp",
                "native/calendar_export.hpp",
                "native/market.hpp",
            ],
            cxx_std=17,
        ),
        Pybind11Extension(
            "app.domain._workflow",
            ["native/workflow.cpp"],
            cxx_std=17,
        ),
        Pybind11Extension(
            "app.domain._calendar_import",
            ["native/calendar_import.cpp"],
            cxx_std=17,
        ),
    ],
)
