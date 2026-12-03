import os, sys

# Make the backend modules (diff_parser, github_client, ...) importable from tests/
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
