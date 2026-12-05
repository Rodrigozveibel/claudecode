# Orquestrador central: hotel + escritório

Um ponto único de entrada para as duas operações. Você escreve a demanda em texto livre ("recebi intimação para contestar uma cobrança indevida", "ocupação caiu 20% nas terças") e o orquestrador:

1. **Classifica e planeja** (roteador): decide quais especialistas trabalham, em que ordem, com que prioridade (P1/P2/P3) e com que instrução.
2. **Executa os especialistas**: etapa 1 em paralelo; etapa 2 recebe os resultados da etapa 1. Exemplo: pesquisa de jurisprudência → redação da peça usando os precedentes encontrados.
3. **Consolida** em uma resposta única quando há mais de um resultado final.
4. **Entrega** um Markdown com resposta, plano de ação, fontes com link, anexos e o custo da execução. Também grava um log de auditoria.

```
demanda ─► Roteador ─► plano (quem · etapa · instrução · prioridade)
                          │
              ┌───────────┴───────────┐
              ▼                       ▼
        Etapa 1 (paralelo) ──► Etapa 2 (usa a etapa 1)
              └───────────┬───────────┘
                          ▼
             Consolidador (só se > 1 resultado)
                          ▼
          saidas/*.md  +  logs/execucoes.jsonl
```

## Especialistas

| Frente | id | Papel |
|---|---|---|
| Hotel | `hotel_ceo` | Estratégia, investimentos, crise de reputação |
| Hotel | `hotel_cfo` | DRE USALI, caixa, budget, viabilidade |
| Hotel | `hotel_revenue` | Tarifas, restrições, mix de canais, comissões de OTA |
| Hotel | `hotel_coo` | Operação, POPs, escalas, governança, A&B |
| Hotel | `hotel_mkt` | Tráfego pago e orgânico, WhatsApp, CRM, reviews |
| Jurídico | `jur_bancario` | Revisional, fraudes, superendividamento (+ busca no BACEN) |
| Jurídico | `jur_consumidor` | CDC + CPC, escolha de rito, peças |
| Jurídico | `jur_execucao_credor` | Localização de bens, medidas atípicas, IDPJ |
| Jurídico | `jur_execucao_defesa` | Embargos, exceção, impenhorabilidades, prescrição |
| Jurídico | `jur_imobiliario` | Contratos, locação, distrato, matriz de riscos |
| Jurídico | `jur_jurisprudencia` | Pesquisa com link em fontes oficiais (busca na web restrita) |
| Jurídico | `jur_operacao` | Contagem de prazos, D0 a D-1, triagem, delegação |
| Jurídico | `jur_comercial` | Honorários, funil, marketing conforme o Provimento 205/2021 |
| Jurídico | `jur_gestao` | Margem por área, precificação, equipe, automação |

As personas ficam em `orquestrador/agentes/*.md` e são texto puro: dá para ajustar sem mexer em código.

## Instalação

```bash
pip install -e ".[api]"
```

Credencial da API do Claude (uma das duas):

```bash
ant auth login   # ou: export ANTHROPIC_API_KEY=...
```

## Uso

```bash
python -m orquestrador "Fui intimado hoje no DJEN para contestar em ação de cobrança de tarifa bancária"
python -m orquestrador -f demanda.txt
python -m orquestrador --so-rotear "texto"            # mostra só o plano (custa centavos)
python -m orquestrador --agente jur_operacao "texto"  # pula o roteador
python -m orquestrador --listar                       # lista os especialistas
```

API HTTP, para ligar a WhatsApp, e-mail, formulário do site, n8n, Make ou Zapier:

```bash
ORQ_TOKEN=um-segredo-longo uvicorn orquestrador.api:app --port 8000
```

`POST /demandas` com `{"texto": "...", "agente": null, "so_rotear": false}` e o cabeçalho `Authorization: Bearer <ORQ_TOKEN>`.

## Personalizar

- **Contexto do negócio:** `contexto/hotel.md` e `contexto/escritorio.md` (versionados, sem dados sensíveis) mais `contexto/privado/*.md` (fora do git: números reais, honorários, assinatura). Quanto mais dado real, menos premissa genérica nas respostas.
- **Novo especialista:** uma entrada em `AGENTES` (`orquestrador/agentes.py`) e um arquivo `orquestrador/agentes/<id>.md`. O roteador passa a enxergá-lo automaticamente.
- **Variáveis:** `ORQ_MODELO`, `ORQ_MAX_TAREFAS` (padrão 4), `ORQ_LOGAR_DEMANDA=0` (não grava o texto da demanda no log), `ORQ_CONTEXTO`, `ORQ_LOGS`, `ORQ_SAIDAS`.

## Decisões de projeto

- **Um modelo só (Claude Opus 5.5) com `effort` por etapa:** `low` no roteador, `medium` na operação e no marketing, `high` nas peças e finanças. Um modelo único mantém um cache só e evita respostas piores de modelos menores.
- **Fluxo controlado por código, não agente autônomo:** a rota é decidida uma vez, com saída estruturada e validada; a execução é previsível e auditável. Isso importa para trabalho jurídico.
- **Anti-alucinação jurídica:** só o agente de jurisprudência (e o bancário, para a taxa média do BACEN) busca na web, restrito a domínios oficiais e repositórios conhecidos. Precedente com número só entra com link; sem fonte, vem marcado `[VERIFICAR]`. O consolidador é proibido de acrescentar citações.
- **Revisão humana obrigatória** em toda saída jurídica: o código força isso, sem depender do modelo.
- **Fallback em recusas:** se o filtro de segurança recusar um pedido legítimo, a API refaz no modelo recomendado (`fallbacks: "default"`).
- **Prompt caching:** os prompts de sistema são estáveis byte a byte. Data e demanda vão só na mensagem do usuário. A taxa de cache aparece em cada saída.
- **Custo visível:** cada execução mostra tokens, buscas e custo em US$ por etapa. O teto de especialistas por demanda evita gasto descontrolado.

## Segurança e LGPD

- **Este repositório está público.** Torne-o privado antes de colocar qualquer dado real do hotel ou do escritório no contexto versionado.
- `contexto/privado/`, `logs/` e `saidas/` estão no `.gitignore`. Logs e saídas podem conter dados de clientes; guarde-os em local protegido ou use `ORQ_LOGAR_DEMANDA=0`.
- A demanda é enviada à API da Anthropic. Avalie o que entra nela, de acordo com o sigilo profissional e a LGPD.

## Testes

```bash
pip install -e ".[dev]"
pytest
```

Os testes não chamam a API. Um cliente falso cobre o fluxo inteiro (duas etapas, consolidação, pausa da busca na web, recusa, fallback, truncamento, auditoria). Um teste no nível HTTP confirma que o SDK real monta as requisições no formato esperado.

## Próximos passos

1. **Entrada por WhatsApp** (Meta Cloud API, Z-API ou Twilio) chamando `POST /demandas`.
2. **Prazos direto na agenda:** ações P1/P2 do plano viram eventos no Google Agenda ou tarefas no Astrea.
3. **Rascunhos de e-mail** de respostas a clientes e hóspedes no Gmail, para aprovação.
4. **Memória por cliente e por caso**, para o especialista não recomeçar do zero.
5. **Conjunto de avaliação** com 20 a 30 demandas reais, para medir a qualidade a cada mudança de prompt.

O roadmap do PMS do hotel continua em [PMS_ROADMAP.md](PMS_ROADMAP.md).
