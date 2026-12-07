# Serviço de Autenticação

O Auth mantém credenciais, códigos de autorização, sessões de refresh e sessões SSO do navegador no schema PostgreSQL `autenticacao`. A senha é guardada somente como hash Argon2id; o cookie SSO é aleatório e o banco armazena somente seu hash. O serviço consulta o status em Perfis e a associação de papel em Autorização/RBAC antes de autorizar uma sessão.

## OAuth 2.0 implementado

- `GET /v1/oauth/autorizar` inicia Authorization Code + PKCE e mostra a página de autenticação hospedada no Auth, para frontends sem tela de login própria.
- `POST /v1/oauth/entrar` recebe e-mail, senha e o desafio PKCE, vindos da tela de login do frontend ou da página do Auth, e responde `303` para a URL de retorno com `code` e `state`. O frontend que usa tela própria precisa chamar o Auth na mesma origem para ler esse redirecionamento.
- Após um login interativo bem-sucedido, o Auth cria uma sessão SSO de navegador por até 7 dias. Em um novo `GET /v1/oauth/autorizar`, um cookie SSO válido permite emitir um código PKCE novo e redirecionar ao callback sem pedir a senha outra vez. O Auth confere novamente o status no Perfis e o papel atual no RBAC.
- `POST /v1/oauth/tokens` troca o código de uso único por tokens ou rotaciona um refresh token. O corpo é `application/x-www-form-urlencoded`.
- `POST /v1/oauth/revogar` segue o formato de formulário RFC 7009. Aceita um refresh token ou access token assinado e revoga a família inteira da sessão; para sessões ligadas por SSO, encerra também a sessão SSO e as demais famílias emitidas por ela. Sucesso idempotente não revela se o token era conhecido. Falha de persistência retorna `503`.
- `POST /v1/oauth/introspeccao` confirma estado de sessão e devolve `active`, `sub`, `jti` e `role`; exige credencial de serviço de Autorização/RBAC.
- `POST /v1/oauth/tokens` também implementa `grant_type=client_credentials` quando `OAUTH_CLIENT_CREDENTIALS_ENABLED=true`. Exige `client_secret_basic`, `resource` (URI absoluta) e `scope`; emite somente access token RS256, sem refresh.
- `python -m src.gerenciar_clientes_servico criar <client_id>` cria um cliente e exibe o segredo uma vez. Os comandos `rotacionar <client_id>` e `desativar <client_id>` trocam o segredo ou impedem novas emissões. A rotação substitui imediatamente o segredo anterior e não reativa um cliente desativado.
- O RBAC expõe `POST /v1/tokens/validar`: recebe o access token em `Authorization: Bearer`, confirma revogação online no Auth e confere o papel atual antes de devolver `ativo`, `conta_id` e `role`. Token inválido/revogado retorna `401`; dependência indisponível retorna `503`.
- `GET /.well-known/jwks.json` publica as chaves públicas RS256 atuais e anteriores.
- `GET /.well-known/oauth-authorization-server` publica os metadados e grants habilitados.

O access token de usuário usa `typ=at+jwt`, `kid`, `iss`, `sub` UUID, `aud`, `iat`, `exp`, `jti`, `client_id` e `role`, com validade de 25 minutos. O papel vem da consulta interna ao RBAC. Refresh tokens são opacos, armazenados somente como hash, rotacionados em uso e compartilhados pelo PostgreSQL para múltiplas instâncias. O cookie SSO é `HttpOnly`, `Secure`, `SameSite=Lax`, sem domínio compartilhado, e contém apenas um identificador aleatório; trocar a senha também revoga as sessões SSO.

O access token M2M tem validade configurável de 1 a 15 minutos (10 por padrão), `sub=servico:<client_id>`, `client_id` e `scope`; não contém `role`, `sid`, claims pessoais nem refresh token. A validade curta limita o tempo de uso de tokens já emitidos: desativar ou rotacionar um cliente impede novas emissões, mas tokens existentes podem ser aceitos até expirar. Consumidores que exijam revogação imediata devem consultar a decisão de escopos no RBAC em cada operação protegida. O RBAC valida assinatura por JWKS e compara os escopos com a política atual em `POST /v1/tokens/servico/validar`.

## Recuperação de senha

- `POST /v1/senha/esqueci` recebe o e-mail e responde `202` com a mesma mensagem
  para cadastro existente, endereço desconhecido ou limite atingido.
- O SMTP recebe um link de uso único destinado ao endereço da credencial. O Auth
  armazena o hash do token e limita os envios a 5 por conta em 15 minutos.
  Uma falha de envio libera a vaga e preserva a senha e o último link válido.
- `POST /v1/senha/redefinir` recebe o token do link e a nova senha. Responde
  `204` e encerra os pedidos, o bloqueio de login e as sessões da conta.
  Token desconhecido, usado ou expirado recebe `400`.

O grant de senha (`password`) não é aceito no endpoint de tokens. No login, envie a senha a `/v1/oauth/entrar` e troque o código com o verificador PKCE. Client Credentials fica desativado por padrão até o aceite do contrato pelos consumidores. Quando habilitado, aparece nos metadados OAuth.

## Configuração

1. Copie `.env.example` para `.env` e configure `DATABASE_URL`, caminhos da chave privada RS256 e credenciais serviço a serviço.
2. A chave privada JWT deve ficar fora do Git. O `.env.example` contém somente placeholders.
3. `PERFIS_SERVICE_TOKEN` deve corresponder ao token usado por Perfis ao criar credenciais. `AUTORIZACAO_SERVICE_TOKEN` autentica a consulta de papel e introspecção.
4. Defina `PERFIS_URL`, `AUTORIZACAO_URL`, `OAUTH_CLIENT_ID`, `OAUTH_REDIRECT_URI`, `OAUTH_REDIRECT_URIS`, `CORS_ORIGENS_PERMITIDAS`, `JWT_ISSUER` e `JWT_AUDIENCE` conforme o ambiente. As listas de callbacks e origens usam valores separados por vírgula e devem conter URLs exatas, sem curingas. No RBAC, configure `AUTHENTICACAO_URL` e `AUTHENTICACAO_SERVICE_TOKEN` para a introspecção online.

O CORS do Auth atende os frontends que fazem `fetch` para os metadados OAuth, troca/renovação de tokens e logout. A navegação para `/v1/oauth/autorizar` e o formulário `/v1/oauth/entrar` não dependem de CORS. Em desenvolvimento, o `.env.example` permite as origens `localhost:3000` e `localhost:5173`; no deploy, substitua pelas origens HTTPS publicadas. Registre todos os callbacks de cada aplicativo OAuth em `OAUTH_REDIRECT_URI` e `OAUTH_REDIRECT_URIS`.
5. Configure `SENHA_RECUPERACAO_URL` com a página `/redefinir-senha` do frontend.
   `SENHA_RECUPERACAO_MINUTOS` vai de 1 a 120, com padrão 10. Em Compose, use
   `EMAIL_PROVIDER=smtp`: o Mailpit recebe o SMTP local e exibe a caixa em
   `http://localhost:8025`. No Render Free, configure `EMAIL_PROVIDER=brevo`,
   `BREVO_API_KEY` e `EMAIL_REMETENTE` no formato `Zeppel <email-verificado>`;
   o envio usa a API HTTPS. O remetente precisa estar cadastrado e verificado
   no Brevo. O provedor aceita verificar o endereço individual por código; sem
   autenticação do domínio, ele pode reescrever o remetente para cumprir regras
   de entrega. Também é possível usar `EMAIL_PROVIDER=resend` com domínio próprio
   verificado e `RESEND_API_KEY`. Em ambientes que permitem SMTP, configure
   `SMTP_HOST`, `SMTP_PORT`, `SMTP_SEGURANCA` (`starttls` ou `ssl`),
   `SMTP_USUARIO`, `SMTP_SENHA` e `SMTP_REMETENTE`. Guarde credenciais no
   ambiente e desative o rastreamento de links para essas mensagens.
6. Mantenha `OAUTH_CLIENT_CREDENTIALS_ENABLED=false` até Financeiro, Catálogo e RBAC aprovarem o método Basic, os nomes de `resource`/escopos, `sub` e validade. `OAUTH_SERVICE_TOKEN_MINUTES` limita os tokens de serviço a no máximo 15 minutos.

`PERFIS_STATUS_SERVICE_TOKEN` autentica Auth ao consultar status em Perfis. Ele deve corresponder a `INTERNAL_SERVICE_TOKEN` de Perfis. `PERFIS_SERVICE_TOKEN` autentica Perfis ao criar credenciais em Auth e deve corresponder a `AUTENTICACAO_SERVICE_TOKEN` de Perfis. Mantenha valores distintos para cada direção.

Ao publicar a recuperação, retire as instâncias antigas das rotas de senha,
aplique `alembic upgrade head` e publique Auth e frontend com o contrato novo.
A migração expira todos os tokens anteriores e mantém o histórico do limite.
Falhas do provedor são registradas somente por categoria, sem destinatário,
conteúdo ou credenciais. Sem as variáveis necessárias do provedor selecionado,
o envio falha e a API continua retornando a confirmação genérica. Valide a
entrega na caixa do ambiente antes de liberar a rota ao público.

O procedimento de troca de chave está em [`docs/ROTACAO_CHAVES.md`](docs/ROTACAO_CHAVES.md).

## Migrações

Execute Alembic uma vez por implantação, de forma controlada, antes de iniciar ou escalar as instâncias:

```powershell
python -m pip install -r requirements.txt
python -m alembic upgrade head
python -m alembic current
```

O Auth cria as tabelas de credenciais, sessões de refresh, sessões SSO, códigos OAuth e clientes de serviço no schema `autenticacao`. A inicialização da API não executa migrações. A migração `e8f4a2b6c910` adiciona a persistência SSO e associa códigos/refresh tokens a essa sessão.

### Bancos compartilhados com perfis antigos

O histórico de versões do Auth fica em `autenticacao.alembic_version`. Perfis usa `public.alembic_version`.
Aplicar as migrações do Auth cria a estrutura para as credenciais. Os cadastros antigos de Perfis precisam de tratamento separado.

Antes da migração de Perfis que remove `public.perfis.senha`, use a consulta abaixo para contar os perfis que ainda precisam de credenciais no Auth.

```sql
SELECT count(*) AS perfis_sem_credencial
FROM public.perfis AS p
WHERE NOT EXISTS (
    SELECT 1 FROM autenticacao.credenciais AS c WHERE c.conta_id = p.id
);
```

Se houver pendências, combine com o responsável por Perfis quais contas precisam manter o acesso.
Para essas contas, provisione as credenciais com o mesmo UUID do perfil e valide o acesso antes da remoção da coluna.
Para cadastros de teste que possam perder as credenciais antigas, registre a decisão na issue.
O serviço Auth continua consultando apenas suas próprias tabelas em tempo de execução.

## Testes

Testes unitários e de rotas do Auth:

```powershell
python -m pip install -r requirements.txt
python -m pip install pytest pytest-cov
python -m pytest -q --cov=src --cov-report=term-missing --cov-fail-under=75
```

Para executar o fluxo real entre Auth, Perfis e RBAC, use apenas a pilha PostgreSQL isolada descrita em [`../docs/INTEGRACAO_LOCAL.md`](../docs/INTEGRACAO_LOCAL.md). Não use o Supabase compartilhado em testes que aplicam ou revertem migrações.
