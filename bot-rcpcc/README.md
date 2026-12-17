# Dani - atendente virtual RCPCC do R Zveibel Advogados (Digisac)

Atende leads no WhatsApp pelo Digisac, 24h por dia: entende o caso, **lê foto ou PDF do contrato**, **calcula a taxa
real e compara com a média do Banco Central** da modalidade no mês da contratação, dá uma nota ao lead e **só marca
reunião com quem tem potencial**. Ouve áudio (transcrição) e responde em áudio (opcional). Leads urgentes
(busca e apreensão) vão direto para você.

## Funil (fechamento no próprio WhatsApp)
Abordagem -> qualificação (tipos de contrato, dívida, atraso, cobranças, cartões bloqueados, foto do contrato)
-> geração de valor -> decisões e depoimentos (`knowledge/materiais/`) -> o que está incluso -> objeções
-> história do lead (áudio) -> dois caminhos pela dívida total:
- **até R$ 30 mil:** proposta calculada pelo sistema (até R$ 20 mil: R$ 1.970; até R$ 30 mil: R$ 2.470; à vista ou 30% de entrada + 5x; êxito de 30% da economia, parcelável) ->
  coleta dos dados com **validação de CPF** -> você recebe "CONTRATO FECHADO" e envia contrato, procuração e cobrança;
- **acima de R$ 30 mil:** sem preço no WhatsApp; a Dani agenda reunião online gratuita com o advogado.

**Documentos automáticos (no timbrado `templates/timbrado.pdf`, em PDF e Word):**
- no fechamento: contrato de honorários e procuração preenchidos com os dados do cliente + pré-laudo de juros (a
  procuração vai sempre: ad judicia no processo; na negociação extrajudicial, com poderes para negociar com o banco);
- cliente que não assina por si (curador, procurador, pai/mãe de menor, tutor): contrato e procuração no nome do
  titular, "representado(a) por" quem assina; no ZapSign assina o representante. Amostra:
  `/amostra?secret=...&doc=contrato&rep=curador`;
- no agendamento de reunião: pré-laudo, para o advogado chegar à reunião com o cálculo pronto.
Tudo chega no WhatsApp do advogado como MINUTA para revisar (`ENVIAR_DOCUMENTOS_AO_CLIENTE=false`).

Os roteiros ficam em `knowledge/04_funil_whatsapp.md` e as objeções em `knowledge/03_objecoes.md`, o FAQ em `knowledge/05_faq_nicho.md` e a sequência de reunião em `knowledge/06_reuniao.md`. Edite à vontade.
Valores e limite vêm do `.env` (`HONORARIOS_*`, `LIMITE_FECHAMENTO_WHATSAPP`): a IA nunca inventa preço.

## Como funciona

```
Lead (WhatsApp) -> Digisac -> webhook -> este servidor
                                       |- agrupa mensagens seguidas (8s)
                                       |- áudio -> texto (Groq Whisper)
                                       |- foto/PDF do contrato -> Claude lê
                                       |- Claude conversa + ferramentas:
                                       |     analisar_taxa   (API do BACEN, séries SGS)
                                       |     registrar_lead  (nota 0-100 calculada em código, app/score.py)
                                       |     consultar_horarios / agendar_reuniao (Google Agenda)
                                       |     transferir_humano / encerrar_atendimento
                                       '- resposta -> Digisac (texto ou áudio)
```

- **Quente** (nota >= 55, ou busca e apreensão): oferece reunião e agenda.
- **Morno** (35 a 54): pede o que falta (normalmente o contrato).
- **Frio / desqualificado**: diz com honestidade que provavelmente não compensa e encerra. Se for superendividamento,
  passa para a equipe (Lei 14.181/2021).
- Quando alguém da equipe responde no ticket, o robô **fica calado por 12h** naquele contato.
- Follow-up automático se o lead sumir (só leads do criativo, das 8h às 21h, textos em `app/followup.py`):
  1º 2h depois do silêncio; 2º no dia seguinte às 10h; 3º no mesmo dia às 16h: despedida com alerta, escolhida pelo
  caso: sendo processado ou cobrado (inclusive parcelas atrasadas) = risco de bloqueio e revelia; já mandou documento
  ou recebeu proposta = custo da demora; quer entrar com a ação = prescrição e provas. Depois
  do 3º a Dani **encerra o chamado no Digisac** (sai da fila), salvo se estiver com alguém da equipe. Se o lead
  responde, a régua recomeça e a Dani retoma de onde parou; se alguém da equipe responde, ela para.
- Limpar a fila de conversas antigas paradas: `/limpar-fila?secret=...&dias=2` só conta; com `&executar=true`
  encerra os chamados (sem mandar mensagem ao lead).
- Regra dos 20 minutos (`ASSUMIR_APOS_MINUTOS`, padrão 20; 0 desliga): se o contato escreve e ninguém da equipe
  responde em 20 min (chamado com atendente, conversa que a equipe assumiu, contrato fechado), ou se a Dani transferiu
  e ninguém apareceu, a Dani assume: lê a conversa recente (inclusive o que a equipe escreveu), responde sem
  contradizer o que a equipe combinou e segue atendendo até alguém da equipe escrever de novo. "Ok"/"obrigado" não
  disparam; depois de transferir, ela só retoma sozinha uma vez por dia se o contato não escrever.
- IA fora do ar (créditos da Anthropic, chave recusada, instabilidade): quem escreve recebe "já te respondo", o
  advogado recebe um aviso URGENTE no WhatsApp (no máximo a cada 2h), lembretes e repescagem param, e a Dani responde
  sozinha quem ficou esperando assim que a IA voltar (`/retentar?secret=...` mostra a lista). Mantenha a recarga
  automática ligada em console.anthropic.com > Settings > Billing.
- Repescagem (última tentativa antes de encerrar): `/repescagem?secret=...&dias=1` mostra quem entraria; com
  `&executar=true` a Dani manda a mensagem de alerta do 3º follow-up (cobrado / avançou / quer processar) a cada lead
  parado na fila, um a cada ~30 s, das 8h às 21h. 24h depois, quem não respondeu tem o chamado encerrado; quem
  respondeu segue com a Dani. Fica de fora: cliente/parceiro, reunião marcada, chamado com atendente, chamado já
  fechado e lead cuja última mensagem ficou sem resposta. `&cancelar=true` para quem ainda não recebeu.
- Regras da OAB (Provimento 205/2021) estão no prompt: não promete resultado, não fala de honorários, não orienta
  parar de pagar e se apresenta como assistente virtual.

## Ordens do advogado à Dani

Equipe: os números em `EQUIPE_WHATSAPP` (Railway, separados por vírgula) dão as mesmas ordens que o advogado. Ao
salvar a variável, o servidor reinicia e a Dani se apresenta uma vez a cada número novo; minutas e links de aprovação
vão para o WhatsApp de quem pediu. Tirar o número da variável corta o acesso.

Do número configurado em `ADVOGADO_WHATSAPP`, escreva para o WhatsApp do escritório começando com "Dani" (texto,
áudio ou fotos dos documentos do cliente):

> Dani, manda o contrato para o João Silva, revisional contra o Pan, dívida de 28 mil.

- Não precisa do telefone: a Dani acha o cliente no Digisac pelo nome (nome que ele deu à Dani ou nome do contato),
  lê a conversa dele (inclusive fotos de RG/CNH) e escreve na mesma conversa, mesmo que o chamado esteja com você.
  Se houver dois parecidos, ela pergunta qual. Teste da busca: `/buscar-cliente?secret=...&nome=Fulano`.
- Qualquer outra ação (distrato imobiliário, indenização, usucapião...): descreva com as suas palavras, por exemplo
  "Dani, contrato do Rui, distrato do lote contra a Loteadora X, 2.400 em até 3x no cartão e 15% de êxito". O contrato
  e a procuração saem com a ação que você disse (êxito sobre o proveito econômico, PIX à vista ou cartão); a Dani só
  pergunta se não entender a ação ou se faltar o honorário. Na página de aprovação: tipo "Outro serviço".
  Amostra: `/amostra?secret=...&doc=contrato&tipo=personalizado`.
- Declaração de hipossuficiência: nunca vai na procuração. Só quando você pede ("Dani, faz a declaração de
  hipossuficiência do João"): documento à parte, a minuta vem para você e, ao aprovar, vai ao ZapSign junto (só o
  cliente assina). "Dani, me manda só a procuração do João" manda só ela (também `so=contrato` ou `so=declaracao` em
  `/refazer-contrato`).
- Corrigir sem escrever ao cliente: "Dani, no contrato do João, 1.970 em até 10x e 20% de êxito".
- Data da 1ª parcela: "a primeira vence amanhã" (ou DD/MM): já sai na minuta e na página de aprovação.
- Refazer: "Dani, refaz o contrato do João" gera minutas novas no modelo atual e um link de aprovação novo (o anterior
  deixa de valer). Pelo navegador: `/refazer-contrato?secret=...&contact_id=...&vencimento=DD/MM/AAAA`.
- Pagamento: "Quanto custa para começar" sai dos honorários; o "Como pagar" fica em aberto até você dizer a forma
  deste cliente ("Dani, no contrato do João, ele paga por boleto" ou "pode mandar pro João, PIX à vista") ou preencher
  na página de aprovação. Sem isso o contrato não vai para assinatura.
- Aprovar pelo WhatsApp: "Dani, pode mandar pro João" (o mesmo que o botão da página).
- Contrato e procuração vão ao ZapSign como documentos separados: o contrato com o cliente e o advogado; a
  procuração só com o outorgante (o advogado não assina a procuração). O cliente recebe os dois links.
- ZapSign sem Plano de API (HTTP 402): o contrato e a procuração finais vão em PDFs separados ao seu WhatsApp; suba
  cada um no ZapSign e mande "Dani, manda estes links pro João: https://... https://..." para ela entregar ao cliente.
- Materiais para os leads (decisões, depoimentos, apresentação, checklist): mande o arquivo pelo WhatsApp e diga
  "Dani, guarda como decisão". Ficam no servidor, nunca no GitHub. "Dani, quais materiais tem?" / "apaga a decisão 2".
- Conferir o ZapSign: `/teste-zapsign?secret=...&criar=1` cria um documento de teste, confere o link e apaga (ninguém recebe nada). Contrato que a equipe subiu à mão e o cliente já assinou:
  `/contrato-assinado-a-mao?secret=...&contact_id=...&link=...` (impede reenvio).
- A Dani responde ao advogado a qualquer hora, sem precisar começar com "Dani" (`COMANDOS_SO_COM_NOME=true` volta
  a exigir), e guarda o contexto da conversa por 12 horas.
- A Dani escreve ao cliente pelo número do escritório. Se faltarem dados (CPF, RG, endereço...), ela mesma pede e, com
  eles, você recebe as minutas e o link de aprovação. Com os dados completos (ou "eu preencho"), o link vem na hora.
- Aprovando no link, o contrato vai para o ZapSign, a Dani manda o link de assinatura ao cliente e você recebe no
  WhatsApp o seu link para assinar pelo escritório (o aviso de "assinado" sai quando o cliente assina e lembra se
  falta a sua assinatura).
- Honorários: sem valor na ordem, vale o padrão (até o limite). Acima do limite ela pergunta o valor combinado.
- Depois de uma ordem, as mensagens seguintes em 30 minutos continuam a conversa sem precisar do "Dani".
- Mensagens suas que não começam com "Dani" continuam ignoradas. Desligar: `COMANDOS_ADVOGADO=false`.

## Lead do criativo x leads de outras áreas

Cada contato novo é classificado na primeira mensagem:

| Como o robô sabe que veio do criativo RCPCC | Confiabilidade |
|---|---|
| **Conexão/número exclusivo da campanha** (`RCPCC_SERVICE_IDS`) | total |
| **Texto pré-preenchido do link do anúncio** (ex.: `wa.me/55119...?text=Quero%20revisar%20meu%20contrato%20%23RCPCC`) | alta: a maioria não apaga |
| ID do anúncio Click-to-WhatsApp (`RCPCC_AD_IDS`) | só se o Digisac repassar o referral da Meta |
| Palavra-chave na mensagem ("juros abusivos", "revisional") | média |

- **Veio do criativo** -> fluxo RCPCC completo (análise BACEN, nota, reunião online gratuita).
- **Não veio** e `OUTRAS_AREAS_MODO=filtro` (padrão) -> o robô faz no máximo **uma pergunta** para saber se o
  assunto é bancário. Revisão de contrato: segue o fluxo RCPCC. Outro assunto bancário (golpe, conta bloqueada):
  passa para você. Qualquer outro assunto: transfere na hora para o departamento de atendimento
  (`DIGISAC_DEPARTAMENTO_ATENDIMENTO_ID`), sem falar de área com o lead e sem recusar ninguém.
- **Não veio** e `OUTRAS_AREAS_MODO=silencio` -> o robô não responde; o atendimento fica com a equipe como hoje.

## Treinar o robô (sua parte)

Tudo o que estiver em `knowledge/*.md` entra no "cérebro" do robô. Já vêm 3 arquivos:
- `01_escritorio.md` -> **preencha** (endereço, política de honorários, nº OAB).
- `02_teses_bancario.md` -> súmulas e temas do STJ usados na triagem.
- `03_objecoes.md`, `05_faq_nicho.md`, `06_reuniao.md` -> objeções, FAQ do nicho e sequência de reunião.

Para acrescentar material (artigos, roteiro de vendas, decisões do seu TJ), crie novos `.md` nessa pasta e reinicie.
Prefira resumo objetivo a colar 300 páginas de PDF: o robô decide melhor com regras claras.

A **régua de pontuação** fica em `app/score.py`. Ajuste os pesos depois de 30 a 50 leads, olhando quais viraram contrato.

## Passo a passo para colocar no ar

### 1. Contas (custo mensal aproximado)
| Item | Para quê | Custo |
|---|---|---|
| Anthropic API (console.anthropic.com) | o cérebro | ~R$2 a R$6 por lead triado (Claude Opus 5.5) |
| Servidor VPS (Hetzner, DigitalOcean, Hostinger, Contabo) 2 GB RAM | ficar 24h no ar | R$30 a R$60 |
| Domínio/subdomínio (ex.: robo.seudominio.com.br) | URL https do webhook | já tem o do escritório |
| Groq (console.groq.com) - opcional | ouvir áudio | centavos por mês |
| ElevenLabs - opcional | mandar áudio | ~US$5 a US$22 |

### 2. No Digisac
1. Configurações > API: gere um **token**.
2. Descubra o ID da conexão de WhatsApp e do departamento (rode o diagnóstico do passo 4, ele lista).
3. Configurações > Webhooks: crie um webhook para o evento **Mensagem criada (message.created)** apontando para
   `https://robo.SEUDOMINIO.com.br/webhook/digisac?secret=SEU_WEBHOOK_SECRET`.
4. Desligue o chatbot/URA nativo do Digisac nessa conexão, senão os dois respondem.

### 3. No servidor (Ubuntu)
```bash
curl -fsSL https://get.docker.com | sh
```
```bash
git clone <este repositório> && cd claudecode/bot-rcpcc
```
```bash
cp .env.example .env && nano .env
```
Edite `Caddyfile` com seu subdomínio e aponte o DNS (registro A) do subdomínio para o IP do servidor.
```bash
docker compose up -d --build
```
`restart: always` faz o robô voltar sozinho se cair ou se o servidor reiniciar. O Caddy gera o HTTPS sozinho.

### 4. Testar
```bash
docker compose exec robo python -m app.diagnostico
```
```bash
docker compose exec robo python -m app.simulador
```
O simulador deixa você conversar com o robô no terminal, fazendo papel de lead, sem mexer no Digisac.
Teste pelo menos: lead bom de veículo, lead com juros na média, lead com busca e apreensão, lead que pergunta
"vou ganhar?", lead que manda áudio.

Leads e notas: `https://robo.SEUDOMINIO.com.br/leads?secret=SEU_WEBHOOK_SECRET`

Logs ao vivo:
```bash
docker compose logs -f robo
```

### 5. Agenda Google (opcional, recomendado)
1. Google Cloud Console > crie projeto > ative "Google Calendar API" > crie uma **conta de serviço** > baixe a chave JSON.
2. Salve como `data/google-sa.json`.
3. No Google Agenda, compartilhe sua agenda com o e-mail da conta de serviço com permissão
   "Fazer alterações nos eventos".
4. Preencha `GOOGLE_CALENDAR_ID` (seu e-mail) e `LINK_REUNIAO_ONLINE` no `.env`.

Sem isso, o robô coleta dia/turno preferido e avisa você para confirmar manualmente.

## O que precisa ser confirmado antes de ligar para valer
- **Endpoints de envio do Digisac** (`/messages`, `/contacts/{id}/ticket/transfer`): o formato do webhook foi
  confirmado; os de envio seguem a API v1 pública, mas a versão da sua conta pode diferir. O `app.diagnostico` e um
  teste com seu próprio número resolvem.
- **Séries BACEN** 25467 (consignado público) e 25478 (cartão parcelado): conferir no SGS. As demais foram conferidas.
- Se a conexão do Digisac for a **API oficial da Meta**, mensagens depois de 24h sem resposta do lead exigem template
  aprovado; o follow-up automático já respeita essa janela.

## Rodar os testes
```bash
pip install -r requirements.txt && python -m pytest -q
```
