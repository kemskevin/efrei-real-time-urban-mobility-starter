// Pipeline CI/CD — Real-Time Urban Mobility Intelligence
// Images construites : backend (API), etl (pipeline de données), frontend (tableau de bord).
// Chaque image est décrite par « nom:dossier du Dockerfile » dans IMAGES.

pipeline {
  agent any

  options {
    timestamps()
    disableConcurrentBuilds()                         // un seul déploiement à la fois
    buildDiscarder(logRotator(numToKeepStr: '20'))
    timeout(time: 30, unit: 'MINUTES')
  }

  // Jenkins interroge GitHub toutes les ~2 min (la VM n'est pas joignable par webhook)
  triggers { pollSCM('H/2 * * * *') }

  environment {
    DOCKERHUB_USER = 'drkems'
    IMAGES         = 'backend:backend etl:data_pipeline frontend:frontend'
    K8S_HOST       = '192.168.213.20'                 // vm-k8s (ou IP du VPS)
    DEPLOY_USER    = 'deploy'
    APP_URL        = "http://${K8S_HOST}:30800"
    DASHBOARD_URL  = "http://${K8S_HOST}:30501"
  }

  stages {

    stage('Checkout') {
      steps {
        checkout scm
        script {
          env.GIT_SHORT = sh(returnStdout: true, script: 'git rev-parse --short HEAD').trim()
          env.IMAGE_TAG = "${env.BUILD_NUMBER}-${env.GIT_SHORT}"   // ex. 12-a1b2c3d
        }
        echo "Version construite : ${env.IMAGE_TAG}"
      }
    }

    stage('Préparation') {
      steps {
        sh '''
          python3 -m venv .venv
          . .venv/bin/activate
          pip install -q --upgrade pip
          pip install -q -r requirements.txt -r requirements-dev.txt \
                         -r backend/requirements.txt -r data_pipeline/requirements.txt \
                         -r frontend/requirements-python.txt
        '''
      }
    }

    stage('Tests') {
      steps {
        sh '''
          . .venv/bin/activate
          mkdir -p reports
          pytest --cov --cov-report=xml:coverage.xml --cov-report=term \
                 --junitxml=reports/junit.xml        # périmètre défini dans .coveragerc
        '''
      }
      post {
        always { junit 'reports/junit.xml' }
      }
    }

    stage('Analyse SonarQube') {
      steps {
        withSonarQubeEnv('sonarqube') {               // injecte l'URL et le token du serveur
          sh "${tool 'sonar-scanner'}/bin/sonar-scanner -Dsonar.projectVersion=${env.IMAGE_TAG}"
        }
      }
    }

    stage('Quality Gate') {
      steps {
        timeout(time: 5, unit: 'MINUTES') {
          // Attend le verdict envoyé par le webhook SonarQube ; échec -> pipeline arrêté
          waitForQualityGate abortPipeline: true
        }
      }
    }

    stage('Build Docker') {
      steps {
        sh '''
          for image in $IMAGES; do
            name=${image%%:*}; dir=${image#*:}
            docker build -f "$dir/Dockerfile" \
              --build-arg APP_VERSION=$IMAGE_TAG \
              -t $DOCKERHUB_USER/mobility-$name:$IMAGE_TAG \
              -t $DOCKERHUB_USER/mobility-$name:latest .
          done
        '''
      }
    }

    stage('Publication Docker Hub') {
      steps {
        withCredentials([usernamePassword(credentialsId: 'dockerhub',
                                          usernameVariable: 'DH_USER',
                                          passwordVariable: 'DH_TOKEN')]) {
          sh '''
            echo "$DH_TOKEN" | docker login -u "$DH_USER" --password-stdin
            for image in $IMAGES; do
              name=${image%%:*}
              docker push $DOCKERHUB_USER/mobility-$name:$IMAGE_TAG
              docker push $DOCKERHUB_USER/mobility-$name:latest
            done
          '''
        }
      }
    }

    stage('Déploiement Kubernetes') {
      steps {
        // On génère les manifests finaux dans build/ (les fichiers suivis par Git restent intacts)
        sh '''
          rm -rf build && mkdir -p build/k8s
          for f in k8s/*.yaml; do
            sed -e "s#__DOCKERHUB_USER__#$DOCKERHUB_USER#g" \
                -e "s#__IMAGE_TAG__#$IMAGE_TAG#g" "$f" > "build/k8s/$(basename "$f")"
          done
        '''
        sshagent(credentials: ['k8s-deploy-ssh']) {
          sh '''
            SSH="ssh -o StrictHostKeyChecking=accept-new $DEPLOY_USER@$K8S_HOST"
            $SSH 'rm -rf ~/k8s'
            scp -o StrictHostKeyChecking=accept-new -r build/k8s $DEPLOY_USER@$K8S_HOST:~/k8s
            $SSH 'kubectl apply -f ~/k8s/ \
                  && kubectl -n mobility rollout status deployment/backend --timeout=180s \
                  && kubectl -n mobility rollout status deployment/frontend --timeout=180s'
          '''
        }
      }
    }

    stage('Vérification') {
      steps {
        // L'API répond ET c'est bien la version qu'on vient de construire
        sh '''
          curl -fsS --retry 10 --retry-delay 3 --retry-all-errors "$APP_URL/api/health" | tee health.json
          grep -q "\\"version\\":\\"$IMAGE_TAG\\"" health.json
          curl -fsS --retry 10 --retry-delay 3 --retry-all-errors "$DASHBOARD_URL/_stcore/health"
          curl -fsS -o metrics.txt "$APP_URL/metrics"                  # métriques Prometheus exposées
          grep -q "^http_requests_total" metrics.txt
        '''
        sshagent(credentials: ['k8s-deploy-ssh']) {
          sh 'ssh $DEPLOY_USER@$K8S_HOST "kubectl -n mobility get deploy,statefulset,cronjob,pods,svc -o wide"'
        }
      }
    }
  }

  post {
    always {
      sh 'docker logout || true'
      sh 'docker image prune -f || true'               // évite de remplir le disque de vm-ci
    }
    success { echo "Version ${env.IMAGE_TAG} déployée : API ${env.APP_URL}, tableau de bord ${env.DASHBOARD_URL}" }
    failure { echo "Échec : la version en production n'a pas changé." }
  }
}
