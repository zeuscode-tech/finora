"""Validate Stage 02 OpenAPI 3.1 contract with a specialized validator."""
from pathlib import Path
from openapi_spec_validator import validate
from openapi_spec_validator.readers import read_from_filename
path = Path(__file__).parents[2] / 'docs' / 'architecture' / '10_API_Specification.yaml'
spec, base_uri = read_from_filename(str(path))
validate(spec)
print(f'OpenAPI valid: {len(spec["paths"])} paths')
