// Conteúdo dos criativos. Marcação: *texto* = destaque na cor de acento, **texto** = negrito.
// Tipos de slide: cover, text, list, number, compare, check, cta.
// Revisado em dez/2026. Antes de publicar, confira se nenhuma tese citada mudou.

export const carrosseis = [
  {
    slug: '01-golpe-pix',
    tag: 'Golpe do Pix',
    slides: [
      {
        type: 'cover',
        title: 'Caiu no golpe do Pix? O banco *é obrigado* a devolver?',
        sub: 'A resposta honesta é: depende. Veja do que depende e o que fazer nos primeiros minutos.',
      },
      {
        type: 'list',
        kicker: 'Primeiros minutos',
        title: 'Faça isso antes de qualquer outra coisa',
        items: [
          { t: 'Conteste no app do banco', d: 'Use a opção de contestação do Pix (MED). Quanto antes, maior a chance de bloquear o dinheiro.' },
          { t: 'Ligue só pelos canais oficiais', d: 'Telefone do verso do cartão ou do app. Nunca o contato que o golpista passou.' },
          { t: 'Registre boletim de ocorrência', d: 'Pode ser online, na delegacia virtual do seu estado.' },
          { t: 'Guarde tudo', d: 'Prints, comprovantes e números de protocolo.' },
        ],
      },
      {
        type: 'number',
        kicker: 'MED 2.0',
        number: '11',
        unit: 'dias',
        label: 'é a estimativa do Banco Central para a devolução, quando ainda há saldo para bloquear.',
        body: 'Obrigatório desde 02/02/2026, o MED 2.0 segue o dinheiro mesmo quando o golpista espalha o valor por várias contas. Não é garantia: se o dinheiro já saiu do sistema, o bloqueio pode não alcançar.',
        source: 'Resolução BCB nº 493/2025',
      },
      {
        type: 'compare',
        kicker: 'E se o dinheiro não voltar?',
        title: 'Quando o banco pode responder',
        yes: {
          label: 'Pode ser responsabilizado quando…',
          items: [
            'Aprovou transações que destoam do seu perfil: valor, horário ou sequência',
            'Liberou Pix depois de você avisar roubo ou perda do celular',
            'A segurança do próprio banco falhou',
          ],
        },
        no: {
          label: 'Em regra, não responde quando…',
          items: ['O Pix foi feito por você, dentro do seu padrão habitual, sem falha do banco'],
        },
        source: 'Súmula 479/STJ · REsp 2.052.228 · STJ, 3ª Turma, jul/2026',
      },
      {
        type: 'text',
        kicker: 'O detalhe que quase ninguém sabe',
        title: 'Seu extrato é a sua principal prova',
        body: [
          'Para mostrar que a transação era *atípica*, é preciso comparar com o seu comportamento normal.',
          'Por isso, além do comprovante do golpe, guarde o **extrato dos últimos 6 meses**. É ele que mostra o que era e o que não era o seu padrão.',
        ],
      },
      {
        type: 'check',
        kicker: 'Checklist',
        title: 'Leve isto para a análise do seu caso',
        items: [
          'Comprovante(s) do Pix',
          'Protocolo da contestação no app',
          'Protocolos dos atendimentos do banco',
          'Boletim de ocorrência',
          'Prints das conversas com o golpista',
          'Extrato dos últimos 6 meses',
        ],
      },
      { type: 'cta', keyword: 'PIX', promise: 'e eu te envio este checklist completo no direct.' },
    ],
  },

  {
    slug: '02-conta-bloqueada',
    tag: 'Conta bloqueada',
    slides: [
      {
        type: 'cover',
        title: 'Bloquearam sua conta por dívida? *O juiz não vai devolver sozinho.*',
        sub: 'Desde 2024, o STJ exige que você peça. E o prazo é curto.',
      },
      {
        type: 'text',
        kicker: 'Como acontece',
        title: 'O bloqueio chega sem aviso',
        body: [
          'Em uma execução ou cobrança judicial, o juiz pode ordenar o bloqueio de valores pelo sistema **SISBAJUD**.',
          'Normalmente você só descobre quando tenta pagar uma conta e o saldo está *indisponível*.',
        ],
      },
      {
        type: 'number',
        kicker: 'O que a lei protege',
        number: '40',
        unit: 'salários mínimos',
        label: 'em poupança são impenhoráveis, mesmo se você usa a poupança como conta corrente.',
        body: 'Salário, aposentadoria e pensão também têm proteção, com algumas exceções.',
        source: 'Art. 833, IV e X, CPC · STJ, Tema 1.285',
      },
      {
        type: 'text',
        kicker: 'A virada do STJ',
        title: 'Proteção que não é pedida não é aplicada',
        body: [
          'Antes, muitos juízes liberavam esses valores por conta própria.',
          'Em 2024, o STJ decidiu que a impenhorabilidade de até 40 salários mínimos *não pode ser reconhecida de ofício*: o devedor precisa alegar no primeiro momento em que falar no processo.',
        ],
        source: 'STJ, Tema 1.235 (Corte Especial, 2024)',
      },
      {
        type: 'number',
        kicker: 'O prazo',
        number: '5',
        unit: 'dias',
        label: 'para comprovar que o valor bloqueado é impenhorável, contados da intimação.',
        body: 'Não espere o problema se resolver sozinho. Quanto antes o pedido, melhor.',
        source: 'Art. 854, § 3º, CPC',
      },
      {
        type: 'list',
        kicker: 'O que atrapalha',
        title: 'Erros que custam caro',
        items: [
          { t: 'Esperar para ver se resolve', d: 'Não resolve. O STJ exige que você peça.' },
          { t: 'Não provar a origem do dinheiro', d: 'Holerite, extrato do INSS e extratos bancários mostram que o valor é salário, benefício ou reserva.' },
          { t: 'Mover dinheiro para "esconder"', d: 'Pode piorar sua situação no processo.' },
        ],
      },
      { type: 'cta', keyword: 'BLOQUEIO', promise: 'e receba no direct a lista de documentos para pedir o desbloqueio.' },
    ],
  },

  {
    slug: '03-cartao-rotativo',
    tag: 'Cartão de crédito',
    slides: [
      {
        type: 'cover',
        title: 'R$ 1.000 no rotativo *nunca* pode virar mais de R$ 2.000.',
        sub: 'É lei desde 2024, e quase ninguém confere a própria fatura.',
      },
      {
        type: 'text',
        kicker: 'A regra',
        title: 'Juros e encargos têm teto: 100% da dívida',
        body: [
          'Somados, os juros e encargos do **rotativo** e do **parcelamento da fatura** não podem ultrapassar o valor original da dívida.',
          'Ou seja: a dívida pode, *no máximo, dobrar*.',
        ],
        source: 'Lei 14.690/2023 · Resolução CMN 5.112/2023',
      },
      {
        type: 'number',
        kicker: 'Na prática',
        number: '2×',
        unit: 'o valor original',
        label: 'é o máximo que uma dívida do rotativo pode atingir, somando juros e encargos.',
        body: 'Entrou com R$ 1.000: teto de R$ 2.000. Entrou com R$ 3.500: teto de R$ 7.000.',
      },
      {
        type: 'compare',
        kicker: 'Os limites da regra',
        title: 'O que a lei faz e o que não faz',
        yes: {
          label: 'Vale para',
          items: ['Rotativo do cartão', 'Parcelamento do saldo da fatura', 'Dívidas contratadas a partir de 03/01/2024'],
        },
        no: {
          label: 'Não vale para',
          items: ['Empréstimo pessoal, consignado ou cheque especial', 'A taxa mensal em si: a lei limita o total, não a taxa'],
        },
      },
      {
        type: 'list',
        kicker: 'Como conferir',
        title: '3 passos para checar sua fatura',
        items: [
          { t: 'Ache a primeira fatura no rotativo', d: 'O mês em que você pagou menos que o total.' },
          { t: 'Anote o valor que ficou em aberto', d: 'Ele é a base do teto.' },
          { t: 'Some juros e encargos desde então', d: 'Se passaram desse valor, há algo errado.' },
        ],
      },
      {
        type: 'list',
        kicker: 'Passou do teto?',
        title: 'O caminho da reclamação',
        items: [
          { t: 'SAC do banco', d: 'Anote o número do protocolo.' },
          { t: 'Ouvidoria', d: 'Prazo de resposta de até 10 dias úteis.' },
          { t: 'Banco Central e consumidor.gov.br', d: 'Registro oficial da reclamação.' },
          { t: 'Análise jurídica', d: 'Cobrança indevida pode gerar devolução (art. 42, CDC).' },
        ],
      },
      { type: 'cta', keyword: 'CARTÃO', promise: 'e receba no direct o passo a passo para conferir sua fatura.' },
    ],
  },

  {
    slug: '04-superendividamento',
    tag: 'Superendividamento',
    slides: [
      {
        type: 'cover',
        title: 'As parcelas engolem seu salário? *Existe uma lei para isso.*',
        sub: 'E em 2026 o STF ampliou a proteção para quem tem consignado.',
      },
      {
        type: 'text',
        kicker: 'O que é',
        title: 'Não é descontrole. É uma situação prevista em lei.',
        body: [
          'Superendividamento é quando a pessoa, de boa-fé, não consegue pagar suas dívidas de consumo sem comprometer o básico para viver: o *mínimo existencial*.',
          'A lei permite reorganizar todas essas dívidas em um único plano.',
        ],
        source: 'Art. 54-A, CDC (Lei 14.181/2021)',
      },
      {
        type: 'number',
        kicker: 'Mínimo existencial',
        number: 'R$ 600',
        unit: 'por mês',
        label: 'é o valor hoje fixado como mínimo existencial.',
        body: 'Em abril de 2026, o STF determinou que esse valor seja revisto todos os anos, com base em estudos técnicos.',
        source: 'Decreto 11.567/2023 · STF, ADPFs 1005, 1006 e 1097',
      },
      {
        type: 'text',
        kicker: 'O que mudou em 2026',
        title: 'O consignado agora entra na conta',
        body: [
          'O STF derrubou a regra que deixava o consignado fora do cálculo do mínimo existencial.',
          'Na prática: as parcelas descontadas direto do salário ou do benefício *também não podem* comprometer o mínimo para viver.',
        ],
        source: 'STF, ADPFs 1005, 1006 e 1097 (abr/2026)',
      },
      {
        type: 'list',
        kicker: 'Como funciona',
        title: 'A repactuação, passo a passo',
        items: [
          { t: 'Pedido de repactuação', d: 'Na Justiça ou em órgãos como o Procon.' },
          { t: 'Audiência com todos os credores', d: 'Todos negociam ao mesmo tempo um plano único.' },
          { t: 'Plano de até 5 anos', d: 'Preservando o mínimo existencial.' },
          { t: 'Credor que falta sem justificativa', d: 'Tem a cobrança suspensa e fica sujeito ao plano.' },
        ],
        source: 'Arts. 104-A a 104-C, CDC',
      },
      {
        type: 'compare',
        kicker: 'Quais dívidas entram',
        title: 'Nem toda dívida pode ser repactuada',
        yes: {
          label: 'Podem entrar',
          items: ['Cartão de crédito e cheque especial', 'Empréstimos pessoais e consignados', 'Compras parceladas e contas de serviços contínuos'],
        },
        no: {
          label: 'Ficam de fora',
          items: ['Financiamento imobiliário e dívidas com garantia real', 'Crédito rural', 'Compras de luxo de alto valor e dívidas feitas sem intenção de pagar'],
        },
      },
      { type: 'cta', keyword: 'PLANO', promise: 'e receba no direct um roteiro simples para mapear suas dívidas.' },
    ],
  },

  {
    slug: '05-cartao-consignado-rmc',
    tag: 'Cartão consignado',
    slides: [
      {
        type: 'cover',
        title: 'Pediu um empréstimo e está pagando um *cartão que nunca acaba*?',
        sub: 'Aposentados, pensionistas e servidores: vale conferir seu extrato hoje.',
      },
      {
        type: 'text',
        kicker: 'O que é RMC e RCC',
        title: 'Um desconto que não diminui a dívida',
        body: [
          'No cartão de crédito consignado, só o **valor mínimo da fatura** é descontado todo mês do benefício ou do salário.',
          'O restante vira saldo com juros, e a dívida pode *se arrastar por anos*, mesmo com descontos todos os meses.',
        ],
      },
      {
        type: 'list',
        kicker: 'Como identificar',
        title: 'Confira em 2 minutos',
        items: [
          { t: 'Abra o app Meu INSS', d: 'Servidor: confira o contracheque.' },
          { t: 'Entre em "Extrato de Empréstimos"', d: 'Lá aparecem todos os descontos ativos.' },
          { t: 'Procure as siglas RMC ou RCC', d: 'São as reservas de margem para cartão consignado.' },
          { t: 'Não lembra de ter pedido cartão?', d: 'Esse é o sinal de alerta.' },
        ],
      },
      {
        type: 'number',
        kicker: 'O que está acontecendo',
        number: '1.414',
        unit: 'Tema do STJ',
        label: 'vai definir quando esses contratos são válidos e quando são abusivos.',
        body: 'Os processos sobre o assunto estão suspensos em todo o país desde março de 2026, aguardando essa decisão.',
        source: 'STJ, Tema 1.414 (REsp 2.224.599/PE)',
      },
      {
        type: 'text',
        kicker: 'Sem promessa',
        title: 'A decisão ainda não saiu. Desconfie de quem garante resultado.',
        body: [
          'Ninguém sabe ainda o que o STJ vai decidir. Quem promete devolução certa está prometendo o que *não pode cumprir*.',
          'O que você pode fazer agora é se informar e organizar seus documentos.',
        ],
      },
      {
        type: 'check',
        kicker: 'Organize agora',
        title: 'Documentos para ter em mãos',
        items: [
          'Extrato de empréstimos do Meu INSS',
          'Histórico de créditos ou contracheques',
          'Cópia do contrato (peça ao banco)',
          'Faturas do cartão (muita gente nunca recebeu)',
          'Comprovante do valor que caiu na sua conta',
        ],
      },
      { type: 'cta', keyword: 'RMC', promise: 'e receba no direct o passo a passo para conferir seu extrato.' },
    ],
  },
];

// Posts únicos (1080x1350): bons para impulsionar no Meta Ads.
export const posts = [
  {
    slug: 'post-01-conta-bloqueada',
    tag: 'Conta bloqueada',
    title: 'Bloquearam sua conta? *Você tem 5 dias* para pedir a liberação do que é impenhorável.',
    sub: 'Desde 2024, o juiz não libera sozinho. A proteção precisa ser pedida no processo.',
    source: 'Art. 854, § 3º, CPC · STJ, Tema 1.235',
    cta: 'Fale com nossa equipe para entender seu caso.',
  },
  {
    slug: 'post-02-golpe-pix',
    tag: 'Golpe do Pix',
    title: 'Golpe do Pix: o banco *responde* quando falha na segurança.',
    sub: 'Transações fora do seu perfil e Pix liberado após aviso de roubo do celular são exemplos já analisados pelo STJ.',
    source: 'Súmula 479/STJ · REsp 2.052.228',
    cta: 'Entenda se esse é o seu caso.',
  },
  {
    slug: 'post-03-veiculo-cartorio',
    tag: 'Financiamento de veículo',
    title: 'Recebeu notificação de cartório sobre o financiamento do carro? *Não ignore.*',
    sub: 'Desde 2023 o banco pode retomar o veículo sem processo judicial, e o STF validou esse procedimento em 2025. O prazo para agir começa na notificação.',
    source: 'Lei 14.711/2023 · STF, ADI 7.600',
    cta: 'Fale com nossa equipe para entender seu caso.',
  },
];

// Stories (1080x1920): pergunta + área livre para a figurinha de enquete.
export const stories = [
  { slug: 'story-01-golpe-pix', tag: 'Golpe do Pix', title: 'Você sabia que o banco *pode responder* por golpe do Pix?', hint: 'Resposta completa no post de hoje' },
  { slug: 'story-02-conta-bloqueada', tag: 'Conta bloqueada', title: 'Conta bloqueada: o juiz *libera sozinho* o valor impenhorável?', hint: 'Resposta completa no post de hoje' },
  { slug: 'story-03-cartao', tag: 'Cartão de crédito', title: 'Sua dívida do rotativo pode *passar do dobro*?', hint: 'Resposta completa no post de hoje' },
  { slug: 'story-04-superendividamento', tag: 'Superendividamento', title: 'Você sabia que existe uma *lei do superendividamento*?', hint: 'Resposta completa no post de hoje' },
  { slug: 'story-05-rmc', tag: 'Cartão consignado', title: 'Você já conferiu se tem *RMC ou RCC* no seu benefício?', hint: 'Passo a passo no post de hoje' },
];
