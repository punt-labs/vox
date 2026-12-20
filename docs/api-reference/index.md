# Python API reference

Use the asynchronous or synchronous clients to control a running `voxd` daemon.
The daemon owns synthesis, playback, recordings, and audio programs.
See the [Vox README](https://github.com/punt-labs/vox) for installation and CLI usage.

::: punt_vox
    options:
      members: false

## Clients and synthesis

::: punt_vox.client.vox_client.VoxClient

::: punt_vox.client.sync.VoxClientSync

::: punt_vox.core.types.synthesis.SynthesisSpec

::: punt_vox.client.vox_client.SynthesizeResult

## Programs and health

::: punt_vox.core.types.programs.CommandOutcome

::: punt_vox.core.types.health.HealthStatus

::: punt_vox.core.types.programs.ProgramStatus

::: punt_vox.core.types.programs.ProgramSummary

::: punt_vox.core.types.programs.PromptSet

## Errors

::: punt_vox.core.client_errors.VoxError

::: punt_vox.core.client_errors.VoxdConnectionError

::: punt_vox.core.client_errors.VoxdProtocolError

::: punt_vox.core.client_errors.VoxdRejectionError
