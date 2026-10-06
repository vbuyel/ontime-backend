"""Real-time camera AI stream: WebSocket ingest → optional style → JPEG out."""

from realtime_camera.app import camera_lifespan, register_realtime_camera

__all__ = ["camera_lifespan", "register_realtime_camera"]
