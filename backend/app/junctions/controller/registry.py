"""Services depend on the ControllerPort abstraction (DIP). Tests install a fake here."""

from __future__ import annotations

from .port import ControllerPort
from .simulated import SimulatedController

_controller: ControllerPort = SimulatedController()


def get_controller() -> ControllerPort:
    return _controller


def set_controller(controller: ControllerPort) -> ControllerPort:
    global _controller
    previous, _controller = _controller, controller
    return previous
