# Integração Identidade × Logística — contrato de staging

**Ambiente de referência:** staging  
**Status:** endpoint M2M de consulta de entregador implementado e testado em staging.

Este documento registra os contratos disponíveis entre Identidade e Logística. O segredo M2M é provisionado separadamente e deve ser entregue por canal privado; nunca deve ser incluído neste arquivo.

## Serviços e URLs de staging

| Serviço | URL base | Documentação |
|---|---|---|
| Auth | `https://identidade-auth-staging.onrender.com` | [`/docs`](https://identidade-auth-staging.onrender.com/docs) |
| Perfis | `https://identidade-perfis-staging.onrender.com` | [`/docs`](https://identidade-perfis-staging.onrender.com/docs) |
| Autorização/RBAC | `https://identidade-rbac-staging.onrender.com` | [`/docs`](https://identidade-rbac-staging.onrender.com/docs) |

Os serviços podem estar suspensos no plano gratuito. A primeira chamada pode demorar enquanto o Render os inicia.

## O que a Identidade já oferece

### Token de usuário

O Front autentica uma pessoa usando OAuth 2.0 Authorization Code com PKCE. A pessoa informa suas credenciais; o Auth consulta o status da conta em Perfis e o papel atual no RBAC. Só contas ativas recebem tokens.

O access token é um JWT RS256. No staging, o contrato configurado é:

- `iss`: `https://identidade-auth-staging.onrender.com`
- `aud`: `delivery-api` — audiência única da API da plataforma atualmente configurada
- `sub`: UUID da conta/perfil
- `role`: `CLIENTE`, `LOJA`, `ENTREGADOR` ou `ADMIN`
- `iat`, `exp`, `jti`: emissão, validade e identificador do token
- validade: 25 minutos

O Auth publica as chaves públicas em [`/.well-known/jwks.json`](https://identidade-auth-staging.onrender.com/.well-known/jwks.json). O token é assinado, não criptografado: quem o recebe pode ler suas claims. Não deve conter nem ser tratado como substituto de dados pessoais.

**Validação online atualmente implementada para tokens de usuário:** o serviço consumidor envia o access token como Bearer para `POST /v1/tokens/validar` no RBAC. O RBAC consulta o Auth para verificar a sessão e devolve o `conta_id`, o papel e as permissões atuais. Indisponibilidade do RBAC/Auth deve falhar fechada; tokens inválidos recebem `401`, falta de permissão `403` e dependência indisponível `503`.

Validar localmente apenas por JWKS é uma decisão diferente: uma sessão revogada ou papel/permissão alterado pode continuar aceito até o token expirar. Essa estratégia ainda precisa de aprovação explícita para os consumidores de Logística.

### Token de serviço (M2M)

Para chamadas entre serviços sem uma pessoa presente, o Auth suporta Client Credentials no staging. Cada consumidor precisa de seu próprio `client_id` e segredo. O RBAC concede as combinações de audiência e escopo.

- grant: `client_credentials`
- audiência: identificador do serviço destinatário (`resource` solicitado ao Auth)
- escopos: permissões concedidas pelo RBAC, separados por espaço
- validade padrão: 10 minutos
- sem `role` de usuário e sem refresh token
- `sub` identifica o serviço, no formato `servico:<client_id>`

O fluxo está habilitado no staging e desativado por padrão em novas configurações. Para a Frota, o cliente M2M é `logistica_frota`; o escopo concedido é `entregadores:ler_integracao`. A credencial é independente da usada pelo Financeiro. Segredos são entregues por canal privado; não devem entrar neste documento, em issues ou no Git.

#### Obter token M2M da Frota

Faça `POST https://identidade-auth-staging.onrender.com/v1/oauth/tokens`, usando **Basic Auth** com `logistica_frota` como usuário e o segredo fornecido privadamente como senha. Envie `application/x-www-form-urlencoded`:

| Campo | Valor |
|---|---|
| `grant_type` | `client_credentials` |
| `resource` | `https://identidade-perfis-staging.onrender.com` |
| `scope` | `entregadores:ler_integracao` |

A resposta de sucesso é `200 OK`, com `access_token`, `token_type: Bearer`, `expires_in: 600` e o escopo concedido. Use o token no header `Authorization: Bearer <access_token>` ao consultar Perfis. O token dura 10 minutos; solicite outro com Client Credentials quando expirar. Nunca registre o token em logs.

### Dados de perfil disponíveis

Perfis oferece `GET /v1/perfis/{id}`, protegido para serviço M2M com audiência de Perfis e escopo `perfis:ler`. A resposta contém somente `id`, `nome` e `email`.

O contrato acima foi alinhado com Financeiro. Ele não significa que Logística já recebeu esse escopo ou que esses campos sejam suficientes para Logística. O acesso deve seguir necessidade mínima e aprovação entre as equipes.

### Consulta M2M de entregador pela Frota

Foi implementado no serviço Perfis o endpoint específico abaixo para a Frota:

```http
GET /v1/integracoes/logistica/entregadores/{id}
Authorization: Bearer <access_token M2M>
```

A resposta contém somente:

```json
{
  "id": "<UUID do perfil>",
  "nome": "Nome do entregador",
  "telefone": "87999990000",
  "veiculo": "moto",
  "placa": "ABC1D23",
  "criadoEm": "2026-12-05T12:00:00Z"
}
```

O status operacional (`disponivel`, `ocupado`, `inativo`) não é retornado: ele pertence à Frota. O endpoint exige audiência de Perfis (`https://identidade-perfis-staging.onrender.com`) e o escopo `entregadores:ler_integracao`. O `client_id` da Frota é `logistica_frota`. A emissão do token e a consulta foram testadas com sucesso em staging.

O `{id}` é o UUID da conta/perfil do entregador, igual ao `conta_id` devolvido pela validação online do token de usuário no RBAC. A Frota valida o token recebido, extrai `conta_id` e usa esse valor como `{id}` na consulta M2M. Para testes manuais, use o UUID de um registro existente na tabela `public.entregadores`.

#### Validar token de usuário

Frota, Tracking e Despacho validam tokens de usuário online pelo RBAC. Enviem o token original no header `Authorization: Bearer <token>` para `POST https://identidade-rbac-staging.onrender.com/v1/tokens/validar`. Não é necessário corpo JSON. Em sucesso, a resposta contém `ativo`, `conta_id`, `role`, `jti` e `permissoes`. Roles: `CLIENTE`, `LOJA`, `ENTREGADOR` e `ADMIN`. Token inválido, expirado, revogado ou com papel desatualizado resulta em `401`; indisponibilidade da validação resulta em `503`. O `conta_id` é o mesmo UUID usado como `id` em Perfis.

## Responsabilidades e limites

- Perfis fornece os dados cadastrais mínimos do entregador por M2M (`id`, `nome`, `telefone`, `veiculo`, `placa`, `criadoEm`).
- Frota mantém os dados operacionais, como disponibilidade e atribuição de veículo. Perfis não retorna status operacional.
- `logistica_frota` acessa somente a audiência de Perfis e o escopo `entregadores:ler_integracao`.
- Validação online pelo RBAC é para tokens de usuário; M2M é usado pela Frota para consultar dados cadastrais no Perfis. São tokens e finalidades diferentes.
- RabbitMQ não participa desses fluxos.

## Próximos passos após as respostas

1. Logística configura o segredo M2M recebido em canal privado como segredo de ambiente, sem gravá-lo no repositório.
2. A Frota obtém o token M2M pelo Auth, valida tokens de usuário pelo RBAC e usa `conta_id` como ID na consulta de Perfis.
3. As equipes podem completar os testes integrados de sucesso (`200`), token inválido (`401`), escopo insuficiente (`403`), entregador inexistente (`404`) e indisponibilidade (`503`).

## Segurança

- Nunca enviar senha, access token, refresh token, segredo M2M ou chave privada neste documento.
- Não usar tokens de usuário como credenciais permanentes de serviço.
- Não copiar dados pessoais de perfis para Logística sem necessidade e acordo explícitos.
- URLs de staging não são URLs de produção; os valores de produção serão comunicados após o deploy definitivo.
