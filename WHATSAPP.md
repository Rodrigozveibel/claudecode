# Como ligar o orquestrador ao WhatsApp

Depois de configurado, você manda mensagem para um número de WhatsApp e recebe a resposta ali mesmo: o texto em mensagens e o documento completo em Word (.docx). Pode encaminhar PDF ou foto (intimação, contrato, extrato) e escrever o que precisa.

**Tempo estimado de configuração:** 1 a 2 horas na primeira vez. Se tiver alguém de TI de confiança, esse guia é o que essa pessoa precisa.

> Os nomes dos menus da Meta e do Render mudam com o tempo. Se algum botão estiver com outro nome, procure o equivalente.

---

## O que você vai precisar

| Item | Para quê | Custo |
|---|---|---|
| Conta de desenvolvedor da Anthropic (console.anthropic.com) | É o "cérebro": os especialistas rodam aqui | Por uso: centavos a cerca de US$ 1 por demanda |
| Conta no Facebook e um portfólio empresarial na Meta (business.facebook.com) | Usar a API oficial do WhatsApp | Respostas enviadas até 24h depois da sua mensagem não são cobradas pela regra atual da Meta (confirme na página de preços dela) |
| Conta no Render (render.com) | Servidor que fica ligado 24h recebendo as mensagens | Cerca de US$ 7 por mês (plano pago; o gratuito "dorme" e perde as análises em andamento) |
| Um número de celular exclusivo para o assistente | Número que você vai chamar no WhatsApp | Um chip novo. Para começar, a Meta oferece um número de teste gratuito |

**Por que a API oficial e não um serviço mais simples (Z-API, Evolution etc.)?** Esses serviços simulam o WhatsApp Web, o que viola os termos do WhatsApp e pode levar ao banimento do número. Para um escritório, não vale o risco.

---

## Passo 1: chave da Anthropic

1. Entre em **console.anthropic.com**, crie a conta e cadastre um cartão em *Billing*.
2. Em *API Keys*, clique em **Create Key** e copie a chave (começa com `sk-ant-`). Guarde: ela só aparece uma vez.
3. Recomendado: em *Limits*, defina um limite de gasto mensal (ex.: US$ 50) para não ter surpresa.

## Passo 2: criar o app na Meta

1. Entre em **developers.facebook.com** com o seu Facebook e clique em **Meus apps → Criar app**.
2. Escolha o caso de uso de **WhatsApp** (ou o tipo **Empresa**) e vincule ao seu portfólio empresarial. Se não tiver um, a própria tela oferece criar.
3. No painel do app, abra **WhatsApp → Configuração da API** (*API Setup*). Ali você encontra:
   - um **número de teste gratuito**;
   - o **Phone number ID** (identificação do número de telefone): copie;
   - um botão para gerar um **token de acesso temporário** (vale 24 horas, serve para o primeiro teste): copie.
4. No campo **Para** (*To*), adicione o **seu celular** e confirme com o código que chega por WhatsApp.
5. Em **Configurações do app → Básico**, copie a **Chave secreta do aplicativo** (*App Secret*).

## Passo 3: publicar o servidor no Render

1. Antes de tudo, **torne o repositório privado** no GitHub (repositório `claudecode` → *Settings* → final da página → *Change visibility* → *Private*).
2. Entre em **render.com**, crie a conta com o seu GitHub e clique em **New → Web Service**.
3. Escolha o repositório `claudecode` e o branch onde está este código. O Render detecta o `Dockerfile` sozinho.
4. Plano: **Starter** (pago). O gratuito desliga quando fica parado e mata análises no meio.
5. Em **Environment Variables**, cadastre:

| Variável | O que colocar |
|---|---|
| `ANTHROPIC_API_KEY` | a chave do passo 1 |
| `WHATSAPP_TOKEN` | o token do passo 2 |
| `WHATSAPP_PHONE_NUMBER_ID` | o Phone number ID do passo 2 |
| `WHATSAPP_APP_SECRET` | a chave secreta do app do passo 2 |
| `WHATSAPP_VERIFY_TOKEN` | uma senha que **você inventa** (ex.: `giprita-rz-2026-xyz`); vai ser usada no passo 4 |
| `WHATSAPP_NUMEROS_AUTORIZADOS` | seu celular com 55 e DDD, só números (ex.: `5512991234567`). Mais de um: separe por vírgula |
| `ORQ_LOGAR_DEMANDA` | `0` (não guarda o texto das demandas nos registros do servidor) |
| `ORQ_CONTEXTO_PRIVADO_HOTEL` | opcional: números reais do hotel (ADR, ocupação, custos, comissões) |
| `ORQ_CONTEXTO_PRIVADO_ESCRITORIO` | opcional: honorários, metas, nome e OAB para assinatura das peças |

6. Clique em **Deploy**. Quando terminar, o Render mostra o endereço do serviço (ex.: `https://orquestrador-xxxx.onrender.com`). Abra esse endereço no navegador: deve aparecer `"status":"ok"` e `"whatsapp_configurado":true`.

## Passo 4: ligar o WhatsApp ao servidor (webhook)

1. De volta ao app da Meta, abra **WhatsApp → Configuração** (*Configuration*), seção **Webhook**, e clique em **Editar**.
2. **URL de callback:** o endereço do Render seguido de `/whatsapp/webhook` (ex.: `https://orquestrador-xxxx.onrender.com/whatsapp/webhook`).
3. **Token de verificação:** exatamente a senha que você inventou em `WHATSAPP_VERIFY_TOKEN`.
4. Clique em **Verificar e salvar**. Depois, em **Campos do webhook**, assine o campo **messages**.

## Passo 5: testar

1. Na tela *Configuração da API* da Meta, envie a mensagem de teste para o seu celular (o modelo "hello_world"). Isso abre a conversa.
2. Responda essa conversa com **/ajuda**. Em segundos deve chegar a lista de comandos.
3. Mande uma demanda de verdade. Exemplo: *"Revise esta cláusula de multa de um contrato de locação comercial: [cole a cláusula]"*.

Se funcionou, o básico está pronto. Os dois passos abaixo deixam a configuração definitiva.

## Passo 6: token permanente (o temporário vence em 24h)

1. Em **business.facebook.com → Configurações do negócio → Usuários → Usuários do sistema**, adicione um usuário do sistema com função **Administrador**.
2. Em **Atribuir ativos**, dê a ele controle total do **app** e da **conta do WhatsApp**.
3. Clique em **Gerar token**, escolha o app, marque as permissões `whatsapp_business_messaging` e `whatsapp_business_management` e a validade **Nunca expira**.
4. No Render, troque o valor de `WHATSAPP_TOKEN` por esse token novo.

## Passo 7: número definitivo

1. Em **WhatsApp → Configuração da API**, use **Adicionar número de telefone**.
2. O número **não pode estar ativo no WhatsApp comum** (nem no WhatsApp Business do celular). Use um chip novo, ou apague a conta do WhatsApp daquele número antes.
3. A Meta pode pedir a verificação da empresa (CNPJ e documentos) para liberar limites maiores.
4. No Render, troque `WHATSAPP_PHONE_NUMBER_ID` pelo ID do número novo.

---

## Como usar no dia a dia

- **Texto livre:** *"Ocupação caiu 20% nas terças, o que faço?"*, *"Calcule o prazo: intimação disponibilizada hoje no DJEN para réplica"*.
- **PDF ou foto:** encaminhe a intimação ou o contrato. Se quiser, escreva logo depois o que precisa: o sistema espera 45 segundos e junta tudo numa demanda só. Se não escrever, ele analisa o documento e diz o que fazer.
- **Comandos:**
  - `/plano texto`: mostra quem trabalharia na demanda, sem executar (custa centavos)
  - `/agente jur_operacao texto`: chama um especialista direto
  - `/agentes`: lista os especialistas
  - `/ajuda`: instruções

Cada resposta termina com o custo (US$) e o tempo. Toda resposta jurídica chega marcada para revisão, com o .docx no padrão do escritório (Verdana 11, fecho centralizado).

**Ainda não funciona:** áudio (o sistema pede para escrever) e arquivos Word ou Excel enviados por você (mande em PDF).

## Segurança

- Só os números em `WHATSAPP_NUMEROS_AUTORIZADOS` são atendidos. Os outros são ignorados sem resposta, para não revelar que existe um assistente.
- Toda mensagem recebida tem a assinatura da Meta conferida; mensagens forjadas são recusadas.
- O conteúdo das demandas vai para a Anthropic processar. Avalie o que encaminha à luz do sigilo profissional e da LGPD.
- Os registros no Render são temporários (somem a cada atualização do serviço). Para guardar histórico, o próximo passo é gravar num armazenamento próprio.

## Política da Meta sobre IA

Desde janeiro de 2026, os termos da Meta restringem o uso da API do WhatsApp por **fornecedores de IA** que oferecem chatbots de uso geral ao público. O uso aqui é diferente: uma empresa usando IA para o próprio negócio, atendendo só números da própria equipe. Pela leitura que conheço, isso não é o alvo da regra, mas **não consegui conferir o texto atual dos termos**. Leia a seção sobre IA dos *WhatsApp Business Solution Terms* antes de registrar o número definitivo.

## Problemas comuns

| Sintoma | Causa provável |
|---|---|
| A Meta não aceita a URL do webhook | Endereço sem `/whatsapp/webhook` no fim, token de verificação diferente do `WHATSAPP_VERIFY_TOKEN`, ou serviço fora do ar (abra o endereço raiz e confira `status: ok`) |
| Mando mensagem e nada acontece | Seu número não está em `WHATSAPP_NUMEROS_AUTORIZADOS` (precisa do 55 e do DDD); campo **messages** não assinado no webhook; token temporário vencido (passo 6) |
| Chega "⏳ Analisando" e depois "❌ Não consegui concluir" | Veja os logs no Render. Os mais comuns: chave da Anthropic inválida ou sem crédito |
| Erro com "OAuthException" nos logs | Token do WhatsApp vencido ou sem permissão: refaça o passo 6 |
| A Meta mudou a versão da API | Defina a variável `WHATSAPP_GRAPH_VERSION` (ex.: `v25.0`) no Render |
