from functools import lru_cache
import re

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    anthropic_api_key: str = ""
    claude_model: str = "claude-opus-5-5"
    claude_effort: str = "medium"

    digisac_api_url: str = ""
    digisac_token: str = ""
    digisac_service_id: str = ""
    digisac_departamento_advogado_id: str = ""
    webhook_secret: str = ""

    advogado_whatsapp: str = ""
    # números da equipe (separados por vírgula) que dão à Dani as mesmas ordens que o advogado ("Dani, ...")
    equipe_whatsapp: str = ""

    # ===== Origem do lead: quando o robô entra no fluxo RCPCC =====
    # Conexões (serviceId) dedicadas à campanha RCPCC: tudo que chega nelas é RCPCC.
    rcpcc_service_ids: str = ""
    # Texto pré-preenchido do link do anúncio / palavras-chave (separadas por vírgula, sem acento/maiúscula).
    rcpcc_gatilhos: str = "#rcpcc,revisar meu contrato,revisao de contrato,revisional,juros abusivos,juros altos"
    # IDs de anúncios do Meta (Click-to-WhatsApp), se o Digisac repassar o referral no webhook.
    rcpcc_ad_ids: str = ""
    # Quem NÃO veio do criativo: "filtro" (1 pergunta; bancário fica, resto vai p/ atendimento) ou "silencio".
    outras_areas_modo: str = "filtro"
    # Departamento do Digisac que recebe os assuntos não bancários
    digisac_departamento_atendimento_id: str = ""

    # aceita também GROK_API_KEY (erro comum de digitação: Groq com Q é o serviço de transcrição)
    groq_api_key: str = Field("", validation_alias=AliasChoices("groq_api_key", "grok_api_key"))

    @field_validator("groq_api_key")
    @classmethod
    def _so_a_chave_groq(cls, v: str) -> str:
        """Se colaram o exemplo inteiro da Groq (curl ... Bearer gsk_...), fica só a chave."""
        m = re.search(r"gsk_[A-Za-z0-9]+", v or "")
        return m.group(0) if m else (v or "").strip()
    elevenlabs_api_key: str = ""
    elevenlabs_voice_id: str = ""

    google_service_account_json: str = ""
    google_calendar_id: str = ""
    link_agendamento_fallback: str = ""
    link_reuniao_online: str = ""
    horario_inicio: int = 9
    horario_fim: int = 18
    duracao_reuniao_min: int = 30
    fuso: str = "America/Sao_Paulo"

    nome_escritorio: str = "R Zveibel Advogados"
    rodape_contatos: str = "(12) 9 8113-0319  ·  rzadvogados@rz.adv.br  ·  www.rz.adv.br  ·  Instagram @rodrigozveibel"
    enviar_proposta_pdf: bool = True       # manda a proposta em PDF (visual law) junto com os valores
    validade_proposta_dias: int = 7
    nome_advogado: str = "Dr. Rodrigo Zveibel Gonçalves (OAB/SP 347.600)"
    nome_assistente: str = "Dani"
    # quem a Dani apresenta como responsável pela área de cobrança (nas outras áreas: "um advogado da área")
    responsavel_cobranca: str = "Regiane"
    # etiqueta do Digisac aplicada a todo lead que chega pelo criativo bancário (para medir o retorno do anúncio)
    tag_lead_anuncio: str = "Lead Bancário Instagram"
    # quando a Dani conduz a venda (dívida bancária até o limite), manda ao lead a análise preliminar em PDF
    enviar_analise_ao_lead: bool = True
    # ===== Assinatura digital (ZapSign) =====
    asaas_api_key: str = ""                           # vazio = cobrança automática desligada
    asaas_api_url: str = "https://api.asaas.com/v3"   # teste: https://api-sandbox.asaas.com/v3
    asaas_webhook_token: str = ""                     # o mesmo token cadastrado no webhook do Asaas
    zapsign_api_token: str = ""                       # vazio = assinatura automática desligada
    zapsign_api_url: str = "https://api.zapsign.com.br/api/v1"
    zapsign_email_escritorio: str = ""                # opcional: o ZapSign também manda por e-mail o link do advogado
    vencimento_dias: int = 5                          # sugestão de vencimento da 1ª parcela, dias após aprovar
    url_publica: str = ""                             # endereço do robô; vazio = RAILWAY_PUBLIC_DOMAIN

    # ===== Honorários e regra de fechamento =====
    # honorário inicial por faixa de dívida: "teto:valor;teto:valor" (dívida até o teto paga aquele valor)
    honorarios_faixas: str = "20000:1970;30000:2470"
    honorarios_fixo: float = 1970.0           # usado só se não houver faixas (0 e sem faixas = robô não cita valores)
    honorarios_entrada_pct: float = 30.0      # parcelado = entrada de X% + parcelas do saldo
    honorarios_parcelas: int = 5              # nº de parcelas depois da entrada
    honorarios_exito_pct: float = 30.0        # % sobre a economia gerada
    exito_parcelas_max: int = 0               # 0 = "parcelável, condições combinadas"
    # dívidas acima deste valor não fecham no WhatsApp: passam para um advogado da área bancária
    limite_fechamento_whatsapp: float = 30000.0
    # casos abaixo deste valor não seguem: nem proposta, nem reunião, nem encaminhamento comercial
    valor_minimo_caso: float = 20000.0
    # ===== Dados para contrato e procuração (o que faltar sai como [PREENCHER] e você é avisado) =====
    escritorio_razao_social: str = "R ZVEIBEL SOCIEDADE INDIVIDUAL DE ADVOCACIA"
    escritorio_cnpj: str = "23.481.388/0001-95"
    escritorio_registro_oab: str = "117.209"          # registro da sociedade na OAB/SP
    escritorio_endereco: str = "Avenida Itália, nº 606, Jardim das Nações"
    escritorio_cep: str = "12030-212"
    escritorio_cidade: str = "Taubaté/SP"                # cidade da sede e do foro (ex.: Taubaté/SP)
    advogado_nome_completo: str = "RODRIGO ZVEIBEL GONÇALVES"
    nome_tratamento_advogado: str = "Dr. Rodrigo"   # como a Dani se refere a ele com o cliente que ele fechou
    comandos_so_com_nome: bool = False   # true: a Dani só atende o advogado quando a mensagem começa com "Dani"
    comandos_advogado: bool = True    # o advogado dá ordens à Dani ("Dani, manda o contrato...") pelo WhatsApp
    advogado_oab: str = "OAB/SP 347.600"
    advogado_cpf: str = ""                            # opcional: entra na qualificação do contrato
    advogado_qualificacao: str = "brasileiro, casado"  # nacionalidade e estado civil do sócio, no contrato
    # Advogados que recebem a procuração (a lei exige procuração a advogados, indicando a sociedade: EAOAB
    # art. 15, § 3º; CPC art. 105, § 3º). Formato: "NOME, OAB/SP 000.000; NOME, OAB/SP 000.000".
    # Vazio = advogado_nome_completo + advogado_oab.
    advogados_procuracao: str = ""
    # números (com DDD) ou IDs de contato com quem a Dani nunca conversa, separados por vírgula
    contatos_ignorados: str = ""
    # contato já conhecido do escritório (nome interno, pessoa vinculada, atendente fixo, observação ou salvo na
    # agenda): acolher = Dani reconhece e atende como cliente/parceiro, sem funil de venda | silencio | observar
    contato_conhecido_modo: str = "acolher"
    # horas que a Dani espera, depois da última mensagem da equipe, para voltar a acolher um CLIENTE que escrever
    # de novo (lead novo continua fora de vez). Chamado aberto com atendente humano sempre cala a Dani.
    pausa_cliente_horas: int = 24
    # quando um cliente pede notícia, a Dani oferece pedir à equipe o acesso ao Portal do Cliente do Astrea
    oferecer_portal_cliente: bool = True
    # chave pública da API do DataJud (CNJ). O CNJ troca de tempos em tempos: a vigente fica na wiki do DataJud.
    datajud_api_key: str = "cDZHYzlZa0JadVREZDJCendQbXY6SkJlTzNjLV9TRENyQk1RdnFKZGRQdw=="
    digisac_departamento_cobranca_id: str = ""      # vazio = vai para o departamento de atendimento
    digisac_departamento_imobiliario_id: str = ""   # vazio = vai para o departamento de atendimento
    advogado_estado_civil: str = "casado"
    # contrato e procuração vão primeiro para você revisar; true = a Dani também envia ao cliente
    enviar_documentos_ao_cliente: bool = False
    # follow-up depois de 24h sem resposta só funciona em WhatsApp não oficial ou com template aprovado
    followup_fora_janela_24h: bool = False

    def lista(self, campo: str) -> list[str]:
        return [x.strip() for x in getattr(self, campo).split(",") if x.strip()]


    db_path: str = "data/bot.db"
    # segundos esperando o lead terminar de digitar várias mensagens seguidas
    debounce_segundos: float = 8.0
    # horas que o robô fica calado depois que um humano responde no ticket
    pausa_humano_horas: int = 12
    # equipe sem responder o contato (ou sem aparecer depois que a Dani transferiu) por esse tempo: a Dani assume a
    # conversa. 0 desliga. Regra do Dr. Rodrigo: ninguém fica mais de 20 minutos sem resposta.
    assumir_apos_minutos: int = 20


@lru_cache
def settings() -> Settings:
    return Settings()
