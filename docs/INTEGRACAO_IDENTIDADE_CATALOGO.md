# Integração Identidade × Catálogo

**Ambiente:** staging
**Atualizado em:** 29/11/2026
**Status:** contrato da Identidade documentado; aguardamos confirmações do Catálogo e teste integrado com a API deles.

Este documento descreve como o Catálogo pode identificar e autorizar uma pessoa usuária nas rotas de restaurante. O Catálogo continua responsável pelos restaurantes, cardápios, pela relação de propriedade e por decidir quais operações cada papel pode executar.

## Endereços de staging

| Serviço | Endereço |
|---|---|
| Front da Identidade para teste | <https://front-delivery-identidade.pages.dev/> |
| Auth | <https://identidade-auth-staging.onrender.com> |
| Perfis | <https://identidade-perfis-staging.onrender.com> |
| Autorização/RBAC | <https://identidade-rbac-staging.onrender.com> |
| JWKS do Auth | <https://identidade-auth-staging.onrender.com/.well-known/jwks.json> |
| OpenAPI Auth | <https://identidade-auth-staging.onrender.com/docs> |
| OpenAPI Perfis | <https://identidade-perfis-staging.onrender.com/docs> |
| OpenAPI Autorização/RBAC | <https://identidade-rbac-staging.onrender.com/docs> |

O `iss` esperado em staging é `https://identidade-auth-staging.onrender.com`. A audiência padrão no código é `delivery-api`; antes da integração, confirmaremos o valor efetivamente configurado no Auth de staging (`JWT_AUDIENCE`).

## Dados de identidade no access token

Após o login interativo, o Front recebe um access token de usuário. Nas rotas protegidas do Catálogo, envie-o como:

```http
Authorization: Bearer <access_token>
```

Claims relevantes do token:

| Claim | Significado |
|---|---|
| `sub` | UUID da conta na Identidade; corresponde ao ID do perfil. |
| `role` | Papel atual no momento da emissão: `CLIENTE`, `LOJA`, `ENTREGADOR` ou `ADMIN`. |
| `iss` | Emissor Auth da Identidade. |
| `aud` | API destinatária, configurada por ambiente. Valor padrão: `delivery-api`; confirmar o valor de staging antes de validar. |
| `iat`, `exp`, `jti` | Emissão, expiração e identificador do token. |

Os tokens de usuário são assinados com RS256, publicados para validação em JWKS e têm validade de 25 minutos. O token não deve ser usado como fonte de nome, e-mail ou outros dados cadastrais: o Catálogo precisa somente do UUID (`sub`) e do papel (`role`) para este fluxo.

## Validar token e obter o papel/permissões atuais

O contrato atual para validação online é o endpoint do RBAC:

```http
POST https://identidade-rbac-staging.onrender.com/v1/tokens/validar
Authorization: Bearer <access_token_do_usuario>
```

Não é necessário enviar o token em um campo do JSON. Uma resposta `200` tem este formato:

```json
{
  "ativo": true,
  "conta_id": "<uuid-da-conta>",
  "role": "LOJA",
  "jti": "<identificador-do-token>",
  "permissoes": ["perfil:ler_proprio", "perfil:editar_proprio"]
}
```

O RBAC valida a assinatura e consulta o Auth para conferir se o token/sessão continuam ativos; também compara o papel do token com o vínculo atual da conta no RBAC. Assim, logout ou mudança de papel passam a valer na próxima validação online. Se o RBAC ou o Auth estiver indisponível, a resposta é `503`; o serviço consumidor deve tratar isso como dependência indisponível, sem aceitar o token como válido por fallback silencioso.

O endpoint retorna permissões cadastradas pela Identidade. A política específica do Catálogo — por exemplo, exigir `role=LOJA` para criar restaurante — e a verificação de propriedade (`sub == ownerUserId`) continuam sendo responsabilidade do Catálogo. O Catálogo não precisa enviar dados de restaurante à Identidade.

## Login de usuário

O login de pessoa usa Authorization Code + PKCE. Não existe grant de senha para o Catálogo ou para o seu worker. Para um teste manual, pode-se usar o Front de staging da Identidade com uma conta ativa; para integrar o Front do Catálogo, precisamos registrar o callback exato que esse Front usará no Auth.

O Auth atualmente aceita o `client_id` configurado como `OAUTH_CLIENT_ID` (em staging, conferir se é `delivery-app`) e uma lista de callbacks permitidos. Se o Catálogo usar o mesmo cliente OAuth, podemos adicionar o callback dele à lista. Se precisar de um `client_id` independente, isso exige suportar/provisionar um cliente OAuth separado; não presumir que qualquer `client_id` funcionará.

## CORS e callback

Envie à Identidade:

- a origem exata do Front do Catálogo, por exemplo `https://catalogo-exemplo.pages.dev` (sem caminho final);
- a URL de callback OAuth completa, por exemplo `https://catalogo-exemplo.pages.dev/oauth/callback`.

CORS e callback são configurações diferentes: CORS autoriza chamadas HTTP feitas pelo navegador; o callback é o endereço para onde o Auth redireciona o navegador após o login. Só cadastraremos os domínios e caminhos definitivos informados pela equipe. Se o backend do Catálogo chamar o RBAC, o navegador do usuário não precisa chamar o RBAC diretamente nem ter CORS liberado para ele.

## Cadastro de Loja e autorização

- O cadastro de Loja atribui o papel `LOJA` e ativa a conta após a validação matemática do CNPJ (formato e dígitos verificadores). Não há aprovação administrativa nesse fluxo; a validação não consulta a Receita Federal nem comprova a situação jurídica da empresa.
- Auth consulta o estado da conta antes de concluir a autorização. Conta não ativa não recebe token de usuário.
- Para criar/editar restaurante, o Catálogo pode exigir `role=LOJA`; para editar ou excluir, deve verificar também se `sub` corresponde ao dono (`ownerUserId`) armazenado pelo próprio Catálogo.
- Rotas públicas de busca, listagem e cardápio não precisam de token, conforme a política do Catálogo.

## Erros de validação

| HTTP | Significado |
|---|---|
| `401` | Token ausente, inválido, expirado ou revogado. |
| `403` | Usuário autenticado sem o papel/permissão necessária ou sem propriedade do recurso. |
| `503` | RBAC/Auth indisponível durante validação online. |

O Catálogo pode manter o formato de erro comum do projeto, `{"erro": true, "mensagem": "..."}`, nas respostas da própria API.

## O que precisamos confirmar com o Catálogo

1. Aceite de `sub` como UUID no lugar de `Long` para `ownerUserId`.
2. Aceite de `role=LOJA` como requisito para cadastrar restaurante e confirmação de que propriedade será checada no Catálogo.
3. Confirmação de que o Catálogo adotará validação online pelo `POST /v1/tokens/validar`, ou solicitação para alinhar outra estratégia. Validar somente por JWKS não detecta logout nem mudança de papel até o token expirar.
4. Valor final de `aud` aceito no ambiente de staging/compartilhado, após conferência de `JWT_AUDIENCE` no Render.
5. Origem exata do Front e callback OAuth completo.
6. Teste integrado do fluxo: login de uma conta `LOJA`, chamada a uma rota protegida do Catálogo, rejeição sem token/para papel inadequado e verificação de propriedade do restaurante.

## O que não faz parte deste fluxo

- O Catálogo não precisa de Client Credentials para identificar uma pessoa que está usando o Front. Client Credentials é para comunicação serviço-a-serviço sem usuário interativo.
- RabbitMQ não participa do login, da emissão do token, da validação online ou da autorização do Catálogo.
- A Identidade não precisa armazenar os restaurantes nem saber quem é dono de cada restaurante.
