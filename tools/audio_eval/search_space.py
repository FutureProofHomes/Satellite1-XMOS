"""Conditional parameter definitions shared by grid and Optuna TPE trials."""

import math
import re
from copy import deepcopy

from optuna.distributions import CategoricalDistribution, FloatDistribution, IntDistribution

PATH = re.compile(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+")
MISSING = object()


def get_path(config, path):
    value = config
    for key in path.split("."):
        if not isinstance(value, dict) or key not in value:
            return MISSING
        value = value[key]
    return value


def set_path(config, path, value):
    keys = path.split(".")
    for key in keys[:-1]:
        child = config.setdefault(key, {})
        if not isinstance(child, dict):
            raise ValueError(f"{path}: {key} must be an object in the base pipeline")
        config = child
    config[keys[-1]] = value


def scalar(value):
    return (value is None or type(value) in (str, bool, int)
            or type(value) is float and math.isfinite(value))


def choices(values, name):
    if not isinstance(values, list) or not values or not all(map(scalar, values)):
        raise ValueError(f"{name}: expected a nonempty array of scalar values")
    if len(set(values)) != len(values):
        raise ValueError(f"{name}: duplicate or equivalent values")
    return values


class Parameter:
    def __init__(self, spec):
        self.path = spec["path"]
        if not isinstance(self.path, str) or not PATH.fullmatch(self.path):
            raise ValueError(f"invalid parameter path: {self.path!r}")
        allowed = {"path", "when", "choices", "int", "float", "grid", "log", "step"}
        if unknown := set(spec) - allowed:
            raise ValueError(f"{self.path}: unknown fields {sorted(unknown)}")
        kinds = set(spec) & {"choices", "int", "float"}
        if len(kinds) != 1:
            raise ValueError(f"{self.path}: specify exactly one of choices, int, float")
        self.kind = kinds.pop()
        self.when = spec.get("when", {})
        if not isinstance(self.when, dict):
            raise ValueError(f"{self.path}.when: expected an object")
        for path, values in self.when.items():
            if not PATH.fullmatch(path):
                raise ValueError(f"{self.path}: invalid condition path {path!r}")
            choices(values, f"{self.path}.when.{path}")
        if self.kind == "choices":
            if set(spec) & {"grid", "log", "step"}:
                raise ValueError(f"{self.path}: choices already define the grid and distribution")
            self.values = choices(spec["choices"], self.path)
            self.distribution = CategoricalDistribution(self.values)
            return
        bounds = spec[self.kind]
        types = (int,) if self.kind == "int" else (int, float)
        if (not isinstance(bounds, list) or len(bounds) != 2 or
                any(type(n) not in types or not math.isfinite(n) for n in bounds)):
            raise ValueError(f"{self.path}: expected two finite {self.kind} bounds")
        kwargs = {key: spec[key] for key in ("step", "log") if key in spec}
        if "log" in kwargs and type(kwargs["log"]) is not bool:
            raise ValueError(f"{self.path}.log: expected a boolean")
        if "step" in kwargs and (type(kwargs["step"]) not in types or
                                 not math.isfinite(kwargs["step"]) or kwargs["step"] <= 0):
            raise ValueError(f"{self.path}.step: expected a positive {self.kind}")
        distribution = IntDistribution if self.kind == "int" else FloatDistribution
        self.distribution = distribution(*bounds, **kwargs)
        self.values = choices(spec["grid"], f"{self.path}.grid") if "grid" in spec else None
        if self.values is not None:
            low, high, step = self.distribution.low, self.distribution.high, self.distribution.step
            for value in self.values:
                if type(value) not in types or not low <= value <= high:
                    raise ValueError(f"{self.path}.grid: value outside distribution bounds")
                if step:
                    steps = (value - low) / step
                    if not math.isclose(steps, round(steps), rel_tol=0, abs_tol=1e-8):
                        raise ValueError(f"{self.path}.grid: value does not align with the configured step")

    def active(self, pipeline):
        return all(get_path(pipeline, path) in values for path, values in self.when.items())

    def suggest(self, trial):
        dist = self.distribution
        if self.kind == "choices":
            return trial.suggest_categorical(self.path, self.values)
        if self.kind == "int":
            return trial.suggest_int(self.path, dist.low, dist.high, step=dist.step, log=dist.log)
        return trial.suggest_float(self.path, dist.low, dist.high, step=dist.step, log=dist.log)


class SearchSpace:
    def __init__(self, config, sampler):
        allowed = {"baseline", "base_pipeline", "parameters", "constraints"}
        if unknown := set(config) - allowed:
            raise ValueError(f"unknown search-space fields: {sorted(unknown)}")
        self.baseline = config.get("baseline", {})
        self.base = config.get("base_pipeline", self.baseline)
        if not isinstance(self.baseline, dict) or not isinstance(self.base, dict):
            raise ValueError("baseline and base_pipeline must be pipeline objects")
        specs = config["parameters"]
        if not isinstance(specs, list) or not specs or any(not isinstance(spec, dict) for spec in specs):
            raise ValueError("parameters must be a nonempty array of objects")
        self.parameters = [Parameter(spec) for spec in specs]
        paths = {p.path for p in self.parameters}
        if len(paths) != len(self.parameters):
            raise ValueError("duplicate search parameter path")
        earlier = set()
        for p in self.parameters:
            if (any(path in paths - earlier or (path not in earlier and get_path(self.base, path) is MISSING)
                    for path in p.when)):
                raise ValueError(f"{p.path}: conditions must refer to an earlier parameter or a fixed base setting")
            set_path(deepcopy(self.base), p.path, None)
            if sampler == "grid" and p.values is None:
                raise ValueError(f"{p.path}: grid mode requires explicit grid values for numerical ranges")
            earlier.add(p.path)

    def pipeline(self, trial):
        pipeline = deepcopy(self.base)
        for parameter in self.parameters:
            if parameter.active(pipeline):
                set_path(pipeline, parameter.path, parameter.suggest(trial))
        return pipeline

    def grid(self):
        def walk(index, pipeline, point):
            if index == len(self.parameters):
                yield point
                return
            parameter = self.parameters[index]
            if not parameter.active(pipeline):
                yield from walk(index + 1, pipeline, point)
                return
            for value in parameter.values:
                candidate = deepcopy(pipeline)
                set_path(candidate, parameter.path, value)
                yield from walk(index + 1, candidate, {**point, parameter.path: value})

        return walk(0, self.base, {})
