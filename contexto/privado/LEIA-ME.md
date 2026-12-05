# Contexto privado (não vai para o git)

Arquivos com o mesmo nome dos de `contexto/` colocados aqui são somados ao
contexto versionado e entram no prompt dos agentes da frente correspondente:

- `contexto/privado/hotel.md`: números reais do hotel (ADR, ocupação, RevPAR,
  custos, comissões por canal, metas).
- `contexto/privado/escritorio.md`: tabela de honorários, carteira, metas,
  dados de assinatura, modelos internos.

Esta pasta está no `.gitignore`. Mesmo assim: não guarde aqui dados de
clientes identificáveis (nome, CPF, número de processo) sem necessidade.
