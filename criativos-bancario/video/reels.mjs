// Roteiro dos Reels animados (1080x1920, 30 fps).
// Cenas: hook, point, number, list, split, cta. "d" = duração da cena em segundos.
// Marcação: *texto* = destaque. Conferido em dez/2026; revise as teses antes de republicar.

export const reels = [
  {
    slug: 'reel-01-golpe-pix',
    tag: 'Golpe do Pix',
    capa: 'Caiu no golpe do Pix? O banco *é obrigado* a devolver?',
    cenas: [
      { type: 'hook', d: 3.4, title: 'Caiu no golpe do Pix? O banco *é obrigado* a devolver?' },
      { type: 'point', d: 3.0, kicker: 'A resposta honesta', title: '*Depende.*', body: 'E saber do que depende muda tudo.' },
      { type: 'list', d: 5.6, title: 'Nos primeiros minutos', items: ['Conteste no app do banco (MED)', 'Ligue só pelo canal oficial', 'Registre boletim de ocorrência', 'Guarde prints e protocolos'] },
      { type: 'split', d: 6.2, title: 'O banco pode responder quando…',
        yes: ['Aprovou Pix fora do seu perfil', 'Liberou Pix depois do aviso de roubo do celular'],
        noLabel: 'Em regra, não responde', no: ['Pix feito por você, no seu padrão, sem falha do banco'],
        source: 'Súmula 479/STJ · STJ, 3ª Turma, jul/2026' },
      { type: 'point', d: 4.2, kicker: 'O detalhe que decide', title: 'Guarde o extrato dos *últimos 6 meses*', body: 'É ele que prova o que era normal para você.' },
      { type: 'cta', d: 4.6, keyword: 'PIX', promise: 'e receba o checklist completo no direct.' },
    ],
  },
  {
    slug: 'reel-02-conta-bloqueada',
    tag: 'Conta bloqueada',
    capa: 'Bloquearam sua conta? *O juiz não vai devolver sozinho.*',
    cenas: [
      { type: 'hook', d: 3.4, title: 'Bloquearam sua conta? *O juiz não vai devolver sozinho.*' },
      { type: 'number', d: 4.2, kicker: 'O que a lei protege', to: 40, unit: 'salários mínimos', label: 'em poupança, mesmo usada como conta corrente.', source: 'Art. 833, X, CPC · STJ, Tema 1.285' },
      { type: 'point', d: 4.4, kicker: 'Desde 2024', title: 'A proteção *precisa ser pedida*', body: 'O STJ decidiu que o juiz não reconhece de ofício.', source: 'STJ, Tema 1.235' },
      { type: 'number', d: 4.2, kicker: 'O prazo', to: 5, unit: 'dias', label: 'contados da intimação, para provar que o valor é impenhorável.', source: 'Art. 854, § 3º, CPC' },
      { type: 'list', d: 5.2, title: 'Separe agora', items: ['Número do processo', 'Extratos da conta bloqueada', 'Holerite ou extrato do INSS', 'Data da intimação'] },
      { type: 'cta', d: 4.6, keyword: 'BLOQUEIO', promise: 'e receba a lista completa de documentos no direct.' },
    ],
  },
  {
    slug: 'reel-03-cartao-rotativo',
    tag: 'Cartão de crédito',
    capa: 'R$ 1.000 no rotativo *nunca* pode virar mais de R$ 2.000.',
    cenas: [
      { type: 'hook', d: 3.4, title: 'R$ 1.000 no rotativo *nunca* pode virar mais de R$ 2.000.' },
      { type: 'point', d: 4.2, kicker: 'É lei desde 2024', title: 'Juros + encargos: teto de *100%*', body: 'Vale para o rotativo e o parcelamento da fatura.', source: 'Lei 14.690/2023 · Res. CMN 5.112/2023' },
      { type: 'number', d: 4.0, kicker: 'Na prática', to: 2000, prefix: 'R$ ', unit: 'é o teto', label: 'para quem entrou no rotativo com R$ 1.000.' },
      { type: 'list', d: 5.6, title: 'Confira sua fatura', items: ['Ache a 1ª fatura no rotativo', 'Anote o valor que ficou em aberto', 'Some juros e encargos desde então', 'Passou desse valor? Há algo errado'] },
      { type: 'point', d: 4.4, kicker: 'Passou do teto?', title: 'SAC, Ouvidoria e *Banco Central*', body: 'Persistindo, cobrança indevida pode gerar devolução (art. 42, CDC).' },
      { type: 'cta', d: 4.6, keyword: 'CARTÃO', promise: 'e receba o passo a passo no direct.' },
    ],
  },
  {
    slug: 'reel-04-superendividamento',
    tag: 'Superendividamento',
    capa: 'As parcelas engolem seu salário? *Existe uma lei para isso.*',
    cenas: [
      { type: 'hook', d: 3.4, title: 'As parcelas engolem seu salário? *Existe uma lei para isso.*' },
      { type: 'point', d: 4.2, kicker: 'Lei 14.181/2021', title: 'Um plano único com *todos* os credores', body: 'Até 5 anos, preservando o mínimo para viver.' },
      { type: 'number', d: 4.4, kicker: 'Mínimo existencial', to: 600, prefix: 'R$ ', unit: 'por mês', label: 'é o valor hoje. O STF mandou revisar todo ano.', source: 'Decreto 11.567/2023 · STF, ADPFs 1005, 1006 e 1097' },
      { type: 'point', d: 4.6, kicker: 'Novidade de 2026', title: 'O consignado *entra na conta*', body: 'As parcelas descontadas na folha também não podem comprometer o mínimo existencial.', source: 'STF, abr/2026' },
      { type: 'split', d: 5.6, title: 'Quais dívidas entram?', yesLabel: 'Podem entrar', yes: ['Cartão, cheque especial e empréstimos', 'Consignados'],
        noLabel: 'Ficam de fora', no: ['Financiamento imobiliário e garantia real', 'Crédito rural'] },
      { type: 'cta', d: 4.6, keyword: 'PLANO', promise: 'e receba o roteiro para mapear suas dívidas.' },
    ],
  },
  {
    slug: 'reel-05-cartao-consignado-rmc',
    tag: 'Cartão consignado',
    capa: 'Pediu um empréstimo e está pagando um *cartão que nunca acaba*?',
    cenas: [
      { type: 'hook', d: 3.6, title: 'Pediu um empréstimo e está pagando um *cartão que nunca acaba*?' },
      { type: 'point', d: 4.4, kicker: 'RMC e RCC', title: 'Só o *mínimo da fatura* é descontado', body: 'O resto vira saldo com juros, e a dívida pode durar anos.' },
      { type: 'list', d: 5.6, title: 'Confira em 2 minutos', items: ['Abra o app Meu INSS', 'Entre em "Extrato de Empréstimos"', 'Procure RMC ou RCC', 'Não pediu cartão? Atenção'] },
      { type: 'number', d: 4.6, kicker: 'No STJ', to: 1414, unit: 'Tema', label: 'vai decidir quando esses contratos são abusivos. Processos suspensos desde mar/2026.' },
      { type: 'point', d: 4.2, kicker: 'Sem promessa', title: 'Desconfie de quem *garante* resultado', body: 'A decisão ainda não saiu. Agora é hora de organizar seus documentos.' },
      { type: 'cta', d: 4.6, keyword: 'RMC', promise: 'e receba o passo a passo no direct.' },
    ],
  },
];

// Faixas de título para os vídeos gravados (roteiros R1–R5 de LEGENDAS-E-DMS.md).
export const faixas = [
  { slug: 'faixa-r1-golpe-pix', tag: 'Golpe do Pix', title: 'O banco tem que *devolver* o Pix?' },
  { slug: 'faixa-r2-conta-bloqueada', tag: 'Conta bloqueada', title: 'O juiz *não libera* sozinho' },
  { slug: 'faixa-r3-cartao', tag: 'Cartão de crédito', title: 'Sua dívida não pode *passar do dobro*' },
  { slug: 'faixa-r4-superendividamento', tag: 'Superendividamento', title: 'Existe uma *lei* para isso' },
  { slug: 'faixa-r5-rmc', tag: 'Cartão consignado', title: 'Confira seu *extrato* hoje' },
];
