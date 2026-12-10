"""Pydantic model support for Mesh tool annotations and positional inputs."""

import inspect
from collections.abc import Mapping, Sequence, Set
from types import UnionType
from typing import Annotated, Union, get_args, get_origin

from pydantic import BaseModel, TypeAdapter, ValidationError

from .types import BaseTypes


class InvalidModelInput(ValueError):
    """Signal that a wire argument failed its declared model validation."""


def contains_model(annotation: object) -> bool:
    """Find Pydantic models in a resolved tool annotation.

    :param annotation: The declared input or return type.
    :returns: Whether the annotation describes a model or a container of models.
    """
    if inspect.isclass(annotation):
        return issubclass(annotation, BaseModel)

    origin = get_origin(annotation)
    if origin is Annotated:
        return contains_model(get_args(annotation)[0])
    if origin in (
        dict,
        frozenset,
        list,
        set,
        tuple,
        Mapping,
        Sequence,
        Set,
        Union,
        UnionType,
    ):
        return any(contains_model(argument) for argument in get_args(annotation))
    return False


def parse_model_input(adapter: TypeAdapter[object], value: BaseTypes) -> object:
    """Validate a model argument from a Mesh base value.

    :param adapter: The registered input type's Pydantic adapter.
    :param value: An encoded JSON string or a native Mesh base value.
    :returns: The parsed argument to pass to the tool.
    :raises InvalidModelInput: If the value fails validation.
    """
    try:
        if isinstance(value, str):
            return adapter.validate_json(value)
        return adapter.validate_python(value)
    except ValidationError as error:
        raise InvalidModelInput from error
