# Integração Identidade × Logística — proposta para alinhamento

**Ambiente de referência:** staging  
**Status:** contrato inicial para discussão; ainda não há integração específica com Logística aprovada.

Este documento apresenta o que a Identidade já oferece e reúne as perguntas necessárias para definir como Logística vai autenticar usuários e serviços. Ele não concede acesso a dados nem provisiona credenciais.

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

O fluxo está habilitado no staging e desativado por padrão em novas configurações. Para Logística, ainda será necessário aprovar o contrato e provisionar um cliente próprio antes de emitir tokens. Segredos são entregues por canal privado; não devem entrar neste documento, em issues ou no Git.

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

O status operacional (`disponivel`, `ocupado`, `inativo`) não é retornado: ele pertence à Frota. O endpoint exige audiência de Perfis (`https://identidade-perfis-staging.onrender.com`) e o escopo `entregadores:ler_integracao`. O `client_id` acordado para a Frota é `logistica_frota`; o cliente e a permissão ainda precisam ser provisionados no Auth/RBAC e o deploy do Perfis precisa incluir a rota antes do uso em staging.

## O que ainda precisa ser concluído para Logística

Ainda precisam ser concluídos os seguintes pontos do contrato Logística × Identidade:

- quais ações de Logística precisam de autenticação;
- se as chamadas são feitas por um usuário (token de usuário), por um serviço (M2M), ou pelos dois;
- quais dados de cliente, loja ou entregador Logística precisa consultar;
- quais papéis e permissões devem autorizar cada ação;
- a audiência e os escopos próprios de cada consumidor M2M;
- se a validação de token de usuário será online pelo RBAC ou local por JWKS;
- como Logística deve reagir a suspensão, logout, mudança de papel e indisponibilidade;
- se precisa de eventos de integração. RabbitMQ não participa da autenticação nem da autorização atuais.

As rotas de Perfis existentes para entregadores e os estados da conta/operação não são, por si só, uma API de integração autorizada para Logística. A equipe precisa indicar o caso de uso antes de definirmos acesso, escopo ou endpoint.

## Informações que precisamos da equipe de Logística

Para fechar o contrato, pedimos que a equipe responda:

1. **Fluxos:** quais operações Logística realiza e quais precisam de identidade/autorização?
2. **Tipo de chamada:** a operação parte do Front em nome de uma pessoa ou de um worker/serviço?
3. **Dados:** quais campos precisa receber e de qual entidade (cliente, loja, entregador)? Para qual finalidade?
4. **Autorização:** quais papéis podem realizar cada operação? Existe verificação de propriedade, por exemplo, entregador acessando apenas os próprios dados?
5. **M2M, se necessário:** qual é a URL/identificador da API destinatária para `aud`? Quais escopos concretos cada worker precisa?
6. **Revogação:** para tokens de usuário, a equipe aceita consultar o RBAC em cada operação protegida, ou precisa propor validação local e aceitar a janela até `exp`?
7. **Estados operacionais:** Logística precisa consultar ou alterar o estado do entregador? Quais estados e transições são necessários?
8. **Disponibilidade e erros:** quais timeouts/retries serão usados? Como o serviço deve tratar `401`, `403` e `503`?
9. **Teste de staging:** indiquem um fluxo e um perfil de teste sem dados reais desnecessários para validarmos o contrato juntos.

## Próximos passos após as respostas

1. Identidade e Logística registram audiência, escopos, claims, dados e política de validação.
2. Se houver novo endpoint ou permissão, definimos o menor acesso necessário e implementamos/documentamos antes de provisionar o consumidor.
3. Criamos um cliente M2M separado para cada serviço/worker, se aplicável, e entregamos o segredo por canal privado.
4. Executamos um teste de contrato no staging e só então consideramos a integração aprovada.

## Segurança

- Nunca enviar senha, access token, refresh token, segredo M2M ou chave privada neste documento.
- Não usar tokens de usuário como credenciais permanentes de serviço.
- Não copiar dados pessoais de perfis para Logística sem necessidade e acordo explícitos.
- URLs de staging não são URLs de produção; os valores de produção serão comunicados após o deploy definitivo.
