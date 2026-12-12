"""Software telemetry simulator for the Adaptive Learning Green Smart Home.

A software substitute for the planned ESP32 device, for development and
evaluation. It generates SYNTHETIC environmental and appliance readings
from fixed scenario profiles and sends them to the backend's
authenticated endpoint POST /api/v1/telemetry with the simulator key.

It is not hardware: no sensor is read and no appliance is measured.
It never writes to the database; everything goes through the API.

Modules:
    config     settings from SMART_HOME_* environment variables
    scenarios  deterministic scenarios A to F
    device     payload building and sequence numbers
    client     HTTP client with safe retries
    verify     read-only database check
    main       command line (python -m simulator.main)

The package does not import the backend.
"""
