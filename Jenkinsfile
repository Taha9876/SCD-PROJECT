// Delivery pipeline (guide 8.2): after a merge to main, and nightly.
// GitHub Actions has already linted, tested, built and scanned the pull request.
// Jenkins builds the images for the merged commit, tags them by SHA, pushes them,
// deploys to the test cluster, smoke-tests, and (nightly) runs the evaluation.
// A failure stops the pipeline: nothing later runs and nothing is promoted.
pipeline {
  agent any

  triggers {
    // A webhook cannot reach Jenkins on a laptop: poll SCM every 2 minutes instead,
    // and run the full evaluation nightly.
    pollSCM('H/2 * * * *')
    cron('H 2 * * *')
  }

  options {
    timestamps()
    disableConcurrentBuilds()
    buildDiscarder(logRotator(numToKeepStr: '30'))
    timeout(time: 90, unit: 'MINUTES')
  }

  environment {
    TAG = "${env.GIT_COMMIT.take(7)}"
    REGISTRY = "${env.IDEAGATE_REGISTRY ?: ''}"      // e.g. ghcr.io/<owner>; empty = minikube's Docker
    KUBECONFIG = credentials('ideagate-kubeconfig')  // a Jenkins secret file, never in the repository
    NS = 'idea-validator'
  }

  stages {
    stage('Checkout') {
      steps { checkout scm }
    }

    stage('Unit tests') {
      steps {
        sh '''
          python3 -m venv .venv && . .venv/bin/activate
          pip install -q -r requirements-dev.txt
          pytest -q -m "not retrieval" services/verdict services/orchestrator
        '''
      }
    }

    stage('Build') {
      steps { sh './scripts/build_images.sh $TAG' }
    }

    stage('Push') {
      when { expression { return env.REGISTRY?.trim() } }
      steps {
        withCredentials([usernamePassword(credentialsId: 'ideagate-registry', usernameVariable: 'REG_USER', passwordVariable: 'REG_PASS')]) {
          sh 'echo "$REG_PASS" | docker login "${REGISTRY%%/*}" -u "$REG_USER" --password-stdin'
          sh './scripts/push_images.sh $TAG'
        }
      }
    }

    stage('Deploy') {
      // deploy.sh waits for every rollout and runs `kubectl rollout undo` if one fails.
      steps { sh './scripts/deploy.sh $TAG "$REGISTRY"' }
    }

    stage('Smoke') {
      steps {
        sh '''
          kubectl port-forward -n $NS svc/gateway 18000:8000 >/tmp/pf.log 2>&1 &
          PF=$!; sleep 3
          . .venv/bin/activate && python scripts/smoke_test.py http://127.0.0.1:18000; RC=$?
          kill $PF; exit $RC
        '''
      }
      post {
        failure {
          // The new release does not work: put the previous one back.
          sh 'for d in $(kubectl get deploy -n $NS -o name); do kubectl rollout undo $d -n $NS || true; done'
        }
      }
    }

    stage('Eval') {
      when { anyOf { triggeredBy 'TimerTrigger'; expression { return params.RUN_EVAL == true } } }
      steps {
        sh '''
          kubectl delete job eval -n $NS --ignore-not-found
          if [ -n "$REGISTRY" ]; then IMG="$REGISTRY/ideagate-evaluation:$TAG"; else IMG="ideagate/evaluation:$TAG"; fi
          sed -E "s#image: ideagate/evaluation\\$#image: $IMG#" k8s/jobs/eval-job.yaml > /tmp/eval-job.yaml
          kubectl apply -n $NS -f /tmp/eval-job.yaml
          ./scripts/check_eval.sh
        '''
      }
    }
  }

  parameters {
    booleanParam(name: 'RUN_EVAL', defaultValue: false, description: 'Run the full evaluation now (it always runs nightly)')
  }

  post {
    success { echo "Deployed ${env.TAG}" }
    failure { echo 'Pipeline failed, nothing promoted' }
  }
}
