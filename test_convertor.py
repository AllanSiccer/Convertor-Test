"""Tests for the unit converter application."""

import pytest
from convertor import (
    celsius_to_fahrenheit,
    fahrenheit_to_celsius,
    kilometers_to_miles,
    miles_to_kilometers,
    kilograms_to_pounds,
    pounds_to_kilograms,
)


class TestTemperatureConversion:
    def test_celsius_to_fahrenheit_freezing(self):
        assert celsius_to_fahrenheit(0) == 32

    def test_celsius_to_fahrenheit_boiling(self):
        assert celsius_to_fahrenheit(100) == 212

    def test_celsius_to_fahrenheit_body_temp(self):
        assert celsius_to_fahrenheit(37) == pytest.approx(98.6, rel=1e-3)

    def test_fahrenheit_to_celsius_freezing(self):
        assert fahrenheit_to_celsius(32) == 0

    def test_fahrenheit_to_celsius_boiling(self):
        assert fahrenheit_to_celsius(212) == 100

    def test_celsius_fahrenheit_roundtrip(self):
        assert fahrenheit_to_celsius(celsius_to_fahrenheit(25)) == pytest.approx(25)


class TestDistanceConversion:
    def test_kilometers_to_miles(self):
        assert kilometers_to_miles(1) == pytest.approx(0.621371)

    def test_miles_to_kilometers(self):
        assert miles_to_kilometers(1) == pytest.approx(1.60934, rel=1e-4)

    def test_km_miles_roundtrip(self):
        assert miles_to_kilometers(kilometers_to_miles(10)) == pytest.approx(10)

    def test_zero_kilometers(self):
        assert kilometers_to_miles(0) == 0


class TestWeightConversion:
    def test_kilograms_to_pounds(self):
        assert kilograms_to_pounds(1) == pytest.approx(2.20462)

    def test_pounds_to_kilograms(self):
        assert pounds_to_kilograms(1) == pytest.approx(0.453592, rel=1e-4)

    def test_kg_pounds_roundtrip(self):
        assert pounds_to_kilograms(kilograms_to_pounds(70)) == pytest.approx(70)

    def test_zero_kilograms(self):
        assert kilograms_to_pounds(0) == 0
