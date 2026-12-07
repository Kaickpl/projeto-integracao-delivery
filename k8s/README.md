# Kubernetes local

Esta configuração sobe os serviços de Identidade localmente em Kubernetes, sem alterar os serviços do Render. Ela cria um PostgreSQL local isolado e mantém uma instância do banco compartilhada pelos três serviços. Cada API roda em um `Deployment` com duas réplicas e um `Service` interno.

> Não configure estes manifests com a `DATABASE_URL` do Supabase compartilhado. O script gera uma credencial aleatória e um banco local chamado `zeppel_local`.

## Pré-requisitos

- Docker Desktop para Windows, com o mecanismo de containers Linux iniciado.
- Kubernetes habilitado no Docker Desktop e contexto `docker-desktop` selecionado.
- `kubectl`, incluído no Docker Desktop.

No Docker Desktop, abra a área **Kubernetes**, escolha **Create cluster → Kubeadm** e aguarde o cluster de nó único ficar pronto. O modo Kubeadm do Docker Desktop usa o armazenamento local de imagens; assim o Kubernetes encontra as imagens que o script constrói sem enviá-las a um registry. Para começar, esse cluster basta para testar réplicas. Réplicas em um único computador não simulam a falha de uma máquina física. [Guia do Kubernetes no Docker Desktop](https://docs.docker.com/desktop/use-desktop/kubernetes/)

Confirme o contexto local:

```powershell
kubectl config use-context docker-desktop
kubectl get nodes
```

## Subir a pilha

Abra PowerShell na raiz do repositório:

```powershell
Set-Location C:\Users\User\Repositorios\projeto-integracao-delivery
.\k8s\setup-local.ps1
```

O script:

1. confere se o contexto Kubernetes é `docker-desktop` e se o Docker está ativo;
2. constrói as imagens locais dos três serviços;
3. cria Secrets com senha do banco e tokens internos aleatórios, sem gravá-los no Git;
4. inicia PostgreSQL e Mailpit;
5. gera uma chave JWT local e compartilhada pelas réplicas de Auth;
6. aplica uma vez as migrações de Auth, Perfis e RBAC;
7. inicia duas réplicas de cada API.

Na primeira execução, aguarde o build e a inicialização do banco. Execuções seguintes preservam os Secrets e os dados existentes.

## Conferir as réplicas

```powershell
kubectl get deployments,pods,services -n zeppel-local -o wide
kubectl get endpointslices -n zeppel-local
```

O esperado é `2/2` réplicas em cada Deployment de API: `autenticacao`, `perfis` e `autorizacao`. Os Services internos distribuem conexões entre os Pods prontos. PostgreSQL e Mailpit ficam com uma instância cada.

Para aumentar temporariamente Auth para três réplicas:

```powershell
kubectl scale deployment/autenticacao -n zeppel-local --replicas=3
kubectl get pods -n zeppel-local -o wide
```

Para demonstrar a recuperação de um Pod, escolha um dos Pods de Auth e apague apenas esse Pod. O Deployment criará outro para manter a quantidade desejada:

```powershell
$pod = kubectl get pods -n zeppel-local -l app=autenticacao -o name | Select-Object -First 1
kubectl delete -n zeppel-local $pod
kubectl get pods -n zeppel-local -l app=autenticacao -w
```

## Acessar as APIs pelo computador

Abra um terminal PowerShell para cada comando de `port-forward` e mantenha-os abertos:

```powershell
kubectl port-forward -n zeppel-local service/autenticacao 18001:8001
kubectl port-forward -n zeppel-local service/perfis 18002:8002
kubectl port-forward -n zeppel-local service/autorizacao 18003:8003
kubectl port-forward -n zeppel-local service/mailpit 18025:8025
```

Depois, abra:

- Auth Swagger: <http://localhost:18001/docs>
- Perfis Swagger: <http://localhost:18002/docs>
- RBAC Swagger: <http://localhost:18003/docs>
- Mailpit, para ver e-mails locais: <http://localhost:18025>

Dentro do cluster, os serviços se chamam `autenticacao:8001`, `perfis:8002` e `autorizacao:8003`. O Front que rodar localmente deve usar as portas encaminhadas acima; o front publicado continua apontando para os serviços publicados.

## Logs e parada

```powershell
kubectl logs -n zeppel-local deployment/autenticacao --all-pods=true --follow
kubectl logs -n zeppel-local deployment/perfis --all-pods=true --follow
kubectl logs -n zeppel-local deployment/autorizacao --all-pods=true --follow
```

Para parar o cluster local, desabilite o Kubernetes no Docker Desktop. Os Deployments e os dados do banco local permanecem no cluster até removê-los. A exclusão do namespace `zeppel-local` também remove o banco local e a chave JWT persistida.

## Limites desta demonstração

- As réplicas existem somente no computador em que o cluster está rodando; não atendem o front publicado nem o Render.
- O cluster de nó único permite demonstrar Pods, Deployments, Services, réplicas e autorrecuperação. Ele não oferece redundância diante da falha do computador.
- PostgreSQL e Mailpit são dependências locais únicas; os três serviços de API compartilham o PostgreSQL local.
- As migrações são Jobs executados antes das APIs. Não se deve executar uma migração por réplica.
