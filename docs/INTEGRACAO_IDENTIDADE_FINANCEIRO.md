# Integração Identidade × Financeiro

**Ambiente:** staging
**Atualizado em:** 29/11/2026
**Status:** emissão M2M e consulta de perfil testadas manualmente no Postman; falta validação do worker real do Financeiro.

Este documento descreve o contrato para o worker de Notificações do Financeiro consultar os dados mínimos de um perfil. As URLs são de staging e podem acordar com atraso no plano gratuito do Render.

## Endereços

| Serviço | Endereço |
|---|---|
| Front de teste | <https://front-delivery-identidade.pages.dev> |
| Auth | <https://identidade-auth-staging.onrender.com> |
| Perfis | <https://identidade-perfis-staging.onrender.com> |
| Autorização/RBAC | <https://identidade-rbac-staging.onrender.com> |
| OpenAPI Auth | <https://identidade-auth-staging.onrender.com/docs> |
| OpenAPI Perfis | <https://identidade-perfis-staging.onrender.com/docs> |
| OpenAPI Autorização/RBAC | <https://identidade-rbac-staging.onrender.com/docs> |
| JWKS do Auth | <https://identidade-auth-staging.onrender.com/.well-known/jwks.json> |
| Metadados OAuth do Auth | <https://identidade-auth-staging.onrender.com/.well-known/oauth-authorization-server> |

Valores do emissor (`iss`): `https://identidade-auth-staging.onrender.com`.

## Consulta de perfil

O worker usa:

```http
GET https://identidade-perfis-staging.onrender.com/v1/perfis/{id}
Authorization: Bearer <access_token>
```

`{id}` é o UUID da conta/perfil. A resposta `200` contém somente os dados mínimos:

```json
{
  "id": "<uuid-do-perfil>",
  "nome": "<nome>",
  "email": "<email>"
}
```

O endpoint não retorna CPF, telefone, endereço ou senha. Um cadastro cujo provisionamento ainda não terminou pode responder `503`.

## Obter token M2M

O worker usa OAuth 2.0 Client Credentials com `client_secret_basic`. O segredo é individual do consumidor; não é uma senha de usuário. O grant foi habilitado no Auth de staging e o cliente de staging cadastrado é:

```text
client_id: worker-notificacoes-financeiro
```

O segredo **não é incluído neste documento**. Ele deve ser rotacionado antes de ser compartilhado, pois apareceu em capturas de tela durante o teste. Enviar o novo valor diretamente ao responsável do Financeiro por canal privado e guardá-lo no cofre de segredos do worker. Não enviar por issue, repositório ou canal público.

Faça uma requisição `POST` para:

```text
https://identidade-auth-staging.onrender.com/v1/oauth/tokens
```

No Postman, configure **Authorization → Basic Auth**:

- Username: `worker-notificacoes-financeiro`
- Password: segredo M2M recebido por canal privado

Em **Body → x-www-form-urlencoded**, envie estes campos sem espaços ou tabs no início/fim:

| Key | Value |
|---|---|
| `grant_type` | `client_credentials` |
| `resource` | `https://identidade-perfis-staging.onrender.com` |
| `scope` | `perfis:ler` |

Resposta esperada (`200`):

```json
{
  "access_token": "<token-secreto; nao compartilhar>",
  "token_type": "Bearer",
  "expires_in": 600,
  "scope": "perfis:ler"
}
```

Client Credentials não emite refresh token. Quando o access token expirar, o worker solicita outro usando o mesmo grant.

## Claims e validação

O access token M2M é JWT RS256, com `typ=at+jwt`, validade de 10 minutos e estas claims relevantes:

```json
{
  "iss": "https://identidade-auth-staging.onrender.com",
  "sub": "servico:worker-notificacoes-financeiro",
  "aud": "https://identidade-perfis-staging.onrender.com",
  "client_id": "worker-notificacoes-financeiro",
  "scope": "perfis:ler",
  "iat": "<instante-de-emissao>",
  "exp": "<instante-de-expiracao>",
  "jti": "<identificador-do-token>"
}
```

O token M2M não contém `role` de usuário, `sid` nem dados pessoais. Perfis valida localmente a assinatura usando o JWKS do Auth e confere `kid`, `typ`, `iss`, `aud`, expiração e escopo. O worker não precisa consultar o RBAC a cada chamada a esta rota.

O Auth consulta o RBAC no momento da emissão. Remover uma permissão ou desativar o cliente impede novas emissões, mas um token já emitido e validado localmente pode continuar aceito até expirar: no máximo 10 minutos. RabbitMQ não participa da emissão nem da validação deste fluxo.

## Teste no Postman

1. Envie o `POST /v1/oauth/tokens` descrito acima e confirme `200` e `expires_in: 600`.
2. Crie um `GET` para `https://identidade-perfis-staging.onrender.com/v1/perfis/{UUID_DO_PERFIL}`.
3. Em **Authorization → Bearer Token**, use o `access_token` retornado no passo 1.
4. Confirme `200` e os campos `id`, `nome` e `email`.

Este teste no Postman foi concluído em staging. Ainda falta o Financeiro executar a chamada pelo worker real e confirmar que o contrato atende ao uso dele.

## Erros esperados

| HTTP | Significado |
|---|---|
| `400` | Grant/parâmetros inválidos ou Client Credentials não habilitado naquele ambiente. |
| `401` | `client_id`/segredo inválido ou token ausente, inválido ou expirado. |
| `403` | Audiência/escopo não autorizado ou escopo insuficiente. |
| `404` | UUID de perfil inexistente. |
| `503` | Auth/JWKS indisponível, perfil ainda não provisionado ou dependência indisponível. |

## Teste de usuário interativo

Para obter uma sessão de usuário de teste, use o Front publicado e entre com uma conta de staging. O login de usuário segue Authorization Code + PKCE; não há grant de senha. O token de usuário é diferente do token M2M e não deve ser usado pelo worker de Notificações.

Se o Financeiro precisar fazer Authorization Code + PKCE diretamente pelo Postman, será necessário combinar e cadastrar o callback OAuth do Postman no Auth. Não compartilhe um access token de usuário neste documento.

## Confirmações pedidas ao Financeiro

- Confirmar que `resource`/`aud` será `https://identidade-perfis-staging.onrender.com` no staging.
- Confirmar o escopo `perfis:ler`.
- Confirmar que os campos `id`, `nome` e `email` atendem ao worker de Notificações.
- Confirmar que validação local por JWKS e a janela máxima de 10 minutos para efeito de revogação/remoção de escopo atendem ao caso de uso.
- Executar o teste pelo worker real e reportar o resultado sem enviar token ou segredo.

URLs de produção, issuer e audiência deverão ser substituídos pelos endereços do ambiente publicado definitivo quando houver deploy de produção.
