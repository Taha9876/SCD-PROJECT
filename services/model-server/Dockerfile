# syntax=docker/dockerfile:1.7
# M10 fine-tuned scoring model behind llama.cpp's OpenAI-compatible server.
# The GGUF (merged LoRA, Q4_K_M) is not in Git: scripts/fetch_scorer_model.sh
# downloads the release asset into the build context first (Jenkins does this),
# so the running pod needs no internet access.
#   ./scripts/fetch_scorer_model.sh v1 && docker build -f services/model-server/Dockerfile -t ideagate/model-server:$(git rev-parse --short HEAD) .
# Pin the base image by digest after the first pull:
#   docker inspect --format='{{index .RepoDigests 0}}' ghcr.io/ggml-org/llama.cpp:server
FROM ghcr.io/ggml-org/llama.cpp:server
COPY models/scorer/scorer-lora.Q4_K_M.gguf /models/scorer.gguf
USER 10001
EXPOSE 8080
ENTRYPOINT ["/app/llama-server"]
CMD ["--model", "/models/scorer.gguf", "--host", "0.0.0.0", "--port", "8080", "--ctx-size", "4096", "--threads", "2", "--alias", "scorer-lora@v1"]
