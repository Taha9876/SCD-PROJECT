# Jenkins with the Docker CLI, kubectl and Python, for the IdeaGate delivery pipeline.
# The host's Docker socket (or minikube's docker-env) is mounted at run time; the
# kubeconfig is a Jenkins "secret file" credential (id: ideagate-kubeconfig).
FROM jenkins/jenkins:2.479.2-lts-jdk17
USER root
RUN apt-get update \
 && apt-get install -y --no-install-recommends docker.io python3 python3-venv curl \
 && curl -fsSLo /usr/local/bin/kubectl "https://dl.k8s.io/release/v1.31.4/bin/linux/amd64/kubectl" \
 && chmod +x /usr/local/bin/kubectl \
 && rm -rf /var/lib/apt/lists/*
COPY plugins.txt /usr/share/jenkins/ref/plugins.txt
RUN jenkins-plugin-cli --plugin-file /usr/share/jenkins/ref/plugins.txt
USER jenkins
