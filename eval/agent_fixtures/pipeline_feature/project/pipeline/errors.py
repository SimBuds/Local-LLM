"""Errors the command line reports without a traceback."""


class PipelineError(Exception):
    pass


class ConfigError(PipelineError):
    pass


class RecordError(PipelineError):
    pass
