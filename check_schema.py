import engine.tools as tools

tools.initialise(
    db_path='data/theseus.duckdb',
    primitives_path='engine/grammar/primitives.yaml',
    concepts_path='engine/grammar/concepts.yaml',
    objects_path='data/config/client/payd/objects.yaml',
)

import json
schema = tools.describe_schema()
for obj in schema['objects']:
    print(obj['name'], '|', obj['description'][:120])