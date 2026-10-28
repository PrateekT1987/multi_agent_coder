#!/bin/bash
# Pull required Ollama models
echo "Pulling qwen2.5-coder:3b and nomic-embed-text..."
docker exec -it $(docker compose ps -q ollama) ollama pull qwen2.5-coder:3b
docker exec -it $(docker compose ps -q ollama) ollama pull nomic-embed-text
echo "Done"
