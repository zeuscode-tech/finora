"""Validate the OpenAPI 3.1 document and its reviewed implementation matrix."""

from pathlib import Path

from openapi_spec_validator import validate
from openapi_spec_validator.readers import read_from_filename

from matrix import check

path = Path(__file__).parents[2] / "docs" / "architecture" / "10_API_Specification.yaml"
spec, base_uri = read_from_filename(str(path))
validate(spec)
print(
    f'OpenAPI {spec["openapi"]}, API {spec["info"]["version"]} valid: {len(spec["paths"])} paths'
)
check(spec)
