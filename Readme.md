# Equipe 1 — Identidade

[![Testes](https://github.com/Kaickpl/projeto-integracao-delivery/actions/workflows/testes.yml/badge.svg)](https://github.com/Kaickpl/projeto-integracao-delivery/actions/workflows/testes.yml)

Este repositório contém três serviços da plataforma de delivery, desenvolvidos em Python e FastAPI:

| Serviço | Responsabilidade | Porta local |
|---|---|---:|
| Autenticação (`autenticacao`) | Credenciais, login OAuth 2.0, emissão e revogação de tokens | 8001 |
| Perfis (`perfis`) | Cadastro de clientes, lojas, entregadores e administradores | 8002 |
| Autorização/RBAC (`autorizacao`) | Papéis, permissões de cada papel, decisões de autorização e permissões de serviços | 8003 |

## Ambiente publicado e documentação das APIs

Os endereços abaixo são os serviços públicos publicados no Render e o front de demonstração publicado no Cloudflare Pages. Os serviços de backend mantêm `staging` no hostname, mas estão conectados ao banco principal do Supabase; portanto, não trate esse ambiente como uma base de teste isolada. As chamadas ao Render podem demorar na primeira tentativa enquanto um serviço gratuito acorda.

| Serviço | Aplicação publicada | Swagger UI | OpenAPI JSON | ReDoc |
|---|---|---|---|---|
| Front da Identidade | [front-delivery-identidade.pages.dev](https://front-delivery-identidade.pages.dev/) | — | — | — |
| Auth | [identidade-auth-staging.onrender.com](https://identidade-auth-staging.onrender.com/) | [Swagger](https://identidade-auth-staging.onrender.com/docs) | [openapi.json](https://identidade-auth-staging.onrender.com/openapi.json) | [ReDoc](https://identidade-auth-staging.onrender.com/redoc) |
| Perfis | [identidade-perfis-staging.onrender.com](https://identidade-perfis-staging.onrender.com/) | [Swagger](https://identidade-perfis-staging.onrender.com/docs) | [openapi.json](https://identidade-perfis-staging.onrender.com/openapi.json) | [ReDoc](https://identidade-perfis-staging.onrender.com/redoc) |
| Autorização/RBAC | [identidade-rbac-staging.onrender.com](https://identidade-rbac-staging.onrender.com/) | [Swagger](https://identidade-rbac-staging.onrender.com/docs) | [openapi.json](https://identidade-rbac-staging.onrender.com/openapi.json) | [ReDoc](https://identidade-rbac-staging.onrender.com/redoc) |

Endpoints de descoberta do Auth:

- [JWKS](https://identidade-auth-staging.onrender.com/.well-known/jwks.json) — chaves públicas para validar a assinatura dos JWTs.
- [Metadados OAuth](https://identidade-auth-staging.onrender.com/.well-known/oauth-authorization-server) — issuer, endpoints e grants habilitados.

As URLs do Render acima são os endereços públicos dos deploys, não links privados para o painel de administração. Para acompanhar builds, logs ou iniciar um redeploy, entre no workspace do Render e selecione o serviço correspondente. Não coloque credenciais, tokens ou variáveis secretas nesta documentação.

## Fluxos principais

### Cadastro e login de pessoas

Perfis recebe os cadastros dos quatro tipos de conta. As credenciais são enviadas ao Auth, que guarda o hash da senha; o papel é associado no RBAC. Clientes começam com `PENDENTE_APROVACAO`. Contas LOJA ficam `ATIVO` após a validação matemática do CNPJ; contas ENTREGADOR ficam `ATIVO` após validar CPF, CNH (quando exigida) e documentos do veículo. A CNH é checada por formato e dígitos verificadores, sem consulta externa. LOJA e ENTREGADOR não precisam de aprovação administrativa para login. O status operacional do entregador continua começando `INATIVO`, separado do status da conta.

Perfis mantém os dados da conta e da empresa da loja. Categoria, taxa, tempos, pedido mínimo e demais dados comerciais do restaurante são definidos no Catálogo; `valor_minimo_pedido` não faz parte do cadastro nem das respostas da API de Perfis.

O login usa Authorization Code com PKCE. O usuário informa e-mail e senha na tela de login do frontend, que os envia a `POST /v1/oauth/entrar` com o desafio PKCE; a página hospedada em `GET /v1/oauth/autorizar` continua disponível para frontends sem tela própria. Depois, o aplicativo troca o código e o verificador PKCE por tokens. Antes de emitir ou renovar tokens, Auth consulta o status em Perfis e o papel no RBAC. Só contas `ATIVO` recebem tokens.

Os access tokens de usuário são JWT assinados com RS256 e têm validade de 25 minutos. Claims importantes:

- `sub`: UUID `conta_id`;
- `role`: `CLIENTE`, `LOJA`, `ENTREGADOR` ou `ADMIN`;
- `iss`, `aud`, `iat`, `exp` e `jti`.

O Auth publica as chaves públicas em `/.well-known/jwks.json`. Refresh tokens são rotativos e persistidos; o logout revoga a família da sessão. O RBAC oferece `POST /v1/tokens/validar` para conferir o token, a revogação e o papel atual.

### Autorização das rotas (RBAC)

Cada papel tem um conjunto de permissões no formato `recurso:acao` (por exemplo `perfis:alterar_status` ou `loja:operar`), mantido no RBAC. Os quatro papéis são fixos; o ADMIN pode conceder ou remover permissões de cada papel pela API do RBAC, e cada mudança fica registrada na auditoria.

As rotas protegidas de Perfis enviam o token do usuário a `POST /v1/tokens/validar`, que devolve o papel e as permissões atuais. Perfis libera a rota quando o papel tem a permissão; nas permissões `*_proprio`, também confere se o recurso é da própria conta. Sem token: `401`; sem permissão ou recurso de outra conta: `403`; RBAC ou Auth fora: `503`. Não há cache, então uma permissão removida vale na próxima requisição.

Continuam públicos o cadastro (`POST /clientes`, `/lojas`, `/entregadores`), a consulta de CEP e a vitrine de lojas (`GET /lojas`, `GET /lojas/{id}`, `GET /lojas/{id}/horarios`), que não devolve CNPJ, e-mail nem telefone. O cadastro de cliente aceita endereço opcional. Clientes autenticados podem consultar, editar nome/telefone/endereço e excluir a própria conta em `GET`, `PATCH` e `DELETE /clientes/{id}`. A tabela completa de permissões está em [Autorização/RBAC](autorizacao/README.md).

### Tokens para serviços (Client Credentials)

O Auth também implementa `grant_type=client_credentials`, com segredo individual por serviço, escopos e audiência. O RBAC mantém a política de permissões; os tokens M2M não têm `role` de usuário nem refresh token. A validade padrão é 10 minutos.

O fluxo fica **desativado por padrão** (`OAUTH_CLIENT_CREDENTIALS_ENABLED=false`), mas está habilitado no staging. O cliente de teste do worker do Financeiro conseguiu emitir token e consultar `GET /v1/perfis/{id}` no Postman. Perfis valida esse token localmente por JWKS, emissor, audiência e escopo `perfis:ler`; o RBAC autoriza os escopos na emissão pelo Auth. A validade M2M é de 10 minutos e não há refresh token. Falta o Financeiro confirmar formalmente o contrato e executar a integração pelo worker real. RabbitMQ não participa da emissão nem da decisão de autorização. Consulte [Integração com o Financeiro](docs/INTEGRACAO_IDENTIDADE_FINANCEIRO.md) e [Alinhamento Client Credentials](autenticacao/docs/ALINHAMENTO_CLIENT_CREDENTIALS.md).

## Endpoints de referência

| Serviço | Endpoint | Uso |
|---|---|---|
| Auth | `GET /v1/oauth/autorizar` | Página de login hospedada no Auth (Authorization Code + PKCE) |
| Auth | `POST /v1/oauth/entrar` | Recebe e-mail, senha e desafio PKCE da tela do frontend ou da página do Auth; responde `303` com `code` |
| Auth | `POST /v1/oauth/tokens` | Troca código, renova sessão ou, se habilitado, emite token M2M |
| Auth | `POST /v1/oauth/revogar` | Revoga uma sessão de usuário |
| Auth | `POST /v1/senha/esqueci`, `POST /v1/senha/redefinir` | Recuperação por link de uso único enviado ao e-mail cadastrado. A redefinição revoga as sessões da conta |
| Auth | `GET /.well-known/jwks.json` | Publica as chaves para validar assinaturas JWT |
| Perfis | `GET /v1/perfis/{id}` | Devolve `id`, `nome` e `email` a um serviço M2M autorizado com `perfis:ler` |
| Perfis | `POST /clientes`, `/lojas`, `/entregadores` | Cria perfil com provisionamento recuperável; exige `Idempotency-Key` UUID |
| Perfis | `GET`, `PATCH`, `DELETE /clientes/{id}` | Consulta, edita ou exclui a própria conta; exige token e permissão do RBAC |
| Perfis | `/admin/*`, `PATCH`/`DELETE` em `/lojas/{id}` e `/entregadores/{id}` | Exigem token de usuário com a permissão da rota |
| RBAC | `POST /v1/tokens/validar` | Valida token de usuário, confere papel/revogação e devolve as permissões do papel |
| RBAC | `POST /v1/autorizacao/verificar` | Responde se o usuário tem uma permissão |
| RBAC | `/v1/permissoes`, `/v1/papeis`, `/v1/auditoria` | Gestão de permissões por papel e auditoria (exige `rbac:gerenciar`) |
| RBAC | `POST /v1/tokens/servico/validar` | Valida token M2M e os escopos solicitados |

As rotas internas de consulta de status e permissões são destinadas à comunicação entre serviços. Consulte o Swagger de cada serviço para os schemas e respostas completos.

## Executar localmente

Pré-requisitos: Docker e Docker Compose. O Compose principal lê um `.env` em cada serviço. Copie os exemplos e preencha os valores locais; não coloque segredos reais no Git:

```powershell
Copy-Item autenticacao/.env.example autenticacao/.env
Copy-Item perfis/.env.example perfis/.env
Copy-Item autorizacao/.env.example autorizacao/.env
```

Configure os três arquivos com a mesma URL de banco apropriada ao ambiente e alinhe os tokens de serviço entre quem envia e quem recebe cada chamada. Mantenha as chaves JWT fora do repositório. Não use o banco compartilhado para testes destrutivos.

Antes de iniciar as APIs, aplique as migrações uma vez em cada serviço, usando a configuração do ambiente correspondente. Para a pilha local isolada e os comandos exatos, siga [Integração local](docs/INTEGRACAO_LOCAL.md). Não rode migrações de teste no banco compartilhado.

```powershell
docker compose run --rm autenticacao alembic upgrade head
docker compose run --rm perfis alembic upgrade head
docker compose run --rm autorizacao python -m alembic upgrade head
```

Depois, inicie os serviços:

```powershell
docker compose up --build
```

As rotas `/admin/*` de Perfis exigem um ADMIN autenticado. Com os três serviços no ar, crie o primeiro ADMIN uma única vez; a senha é pedida no terminal:

```powershell
docker compose run --rm perfis python -m src.criar_admin_inicial --nome "Nome do Admin" --email admin@exemplo.com --cpf SEU_CPF --telefone 81999990000 --data-nascimento 1990-01-31
```

Os demais administradores são criados por `POST /admin/admins`, com o token desse ADMIN.

Swagger/OpenAPI:

- Auth: <http://localhost:8001/docs>
- Perfis: <http://localhost:8002/docs>
- Autorização/RBAC: <http://localhost:8003/docs>

As migrações são uma etapa controlada e não são executadas automaticamente ao iniciar as instâncias.

## Testes

Cada serviço tem sua própria suíte. Para rodar as três suítes de dentro da raiz em uma única chamada, use o script, que inicia o Pytest separadamente em cada pasta para isolar os pacotes `src` e `tests`:

```powershell
.\testar-tudo.ps1
```

Para rodar somente um serviço, entre na pasta dele (`autenticacao`, `autorizacao` ou `perfis`) e execute `python -m pytest -q`.

```powershell
cd autorizacao
python -m pip install -r requirements-dev.txt
python -m pytest -q --cov=src --cov-report=term-missing --cov-fail-under=75
```

Perfis exige `DATABASE_URL` só para carregar a configuração; os testes unitários não conectam ao banco. Use um valor fictício, por exemplo `postgresql+psycopg://teste:teste@127.0.0.1:5432/nao_conectar`. Nunca use a URL do Supabase compartilhado.

Os testes `*_postgres` do Auth só rodam com `TEST_DATABASE_URL` apontando para um PostgreSQL local descartável (host `127.0.0.1`, banco com nome iniciado por `auth_teste`). Sem essa variável eles são ignorados.

Os testes de integração entre Auth, Perfis e RBAC usam um PostgreSQL local descartável. Siga [Integração local](docs/INTEGRACAO_LOCAL.md); não aponte essa composição para o Supabase compartilhado.

### CI

O workflow [Testes](.github/workflows/testes.yml) roda em todo push e pull request para `main` e `develop`, e também pode ser disparado manualmente na aba Actions:

- testa os três serviços em paralelo com Python 3.12;
- sobe um PostgreSQL 16 descartável para os testes `*_postgres` do Auth;
- falha se algum serviço ficar abaixo de 75% de cobertura;
- soma as linhas dos três serviços e falha se a cobertura agregada ficar abaixo de 80%;
- mostra a tabela de cobertura de cada serviço e o total no resumo da execução.

Os testes de integração entre serviços e o teste de navegador da recuperação de senha não rodam na CI; seguem manuais, conforme [Integração local](docs/INTEGRACAO_LOCAL.md).

## Documentação por serviço

- [Kubernetes local e réplicas](k8s/README.md)
- [Auth: configuração, migrações e testes](autenticacao/README.md)
- [Contrato OAuth e tokens](autenticacao/docs/CONTRATO_OAUTH.md)
- [Rotação das chaves JWT](autenticacao/docs/ROTACAO_CHAVES.md)
- [Código e Swagger de Perfis](perfis/src/api/router.py)
- [Autorização/RBAC](autorizacao/README.md)
- [Integração local dos três serviços](docs/INTEGRACAO_LOCAL.md)
- [Guia de integração com o Financeiro](docs/INTEGRACAO_IDENTIDADE_FINANCEIRO.md)
- [Guia de integração com o Catálogo](docs/INTEGRACAO_IDENTIDADE_CATALOGO.md)

## Pendências conhecidas

- Fazer a suspensão de conta valer na hora: a introspecção do Auth não confere o status, então uma conta suspensa mantém acesso até o access token expirar (até 25 minutos).
- Catálogo: confirmar o uso de `sub` UUID e `role=LOJA`, escolher/aceitar a validação online pelo RBAC, informar a origem do Front e o callback OAuth, e realizar um teste integrado com a API do Catálogo.
- Financeiro: confirmar formalmente audiência, escopo `perfis:ler`, campos `id`/`nome`/`email` e validação local por JWKS; testar pelo worker real. O segredo do cliente deve ser rotacionado antes de ser entregue por canal privado, pois apareceu em capturas de tela durante o teste.
- Confirmar o valor efetivo de `JWT_AUDIENCE` no staging antes de compartilhar o contrato de tokens de usuário; o padrão no código é `delivery-api`.
