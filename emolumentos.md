# Atualização da tabela de emolumentos — Registro de Imóveis de Minas Gerais

Preciso atualizar o arquivo `tabela_registro_imoveis_mg_2026_item_5e.json`, utilizado pelo sistema para estimar os custos de registro de imóveis arrematados em leilões.

## Objetivo

Manter uma tabela estruturada com os valores de emolumentos do Registro de Imóveis de Minas Gerais, especificamente:

- Tabela 4 — Atos do Oficial de Registro de Imóveis.
- Item 5, alínea "e" — Escritura pública, instrumento particular e título judicial com conteúdo financeiro.

## Fontes obrigatórias

Priorize sempre as fontes oficiais:

1. TJMG — Portal de Custas e Emolumentos:
https://portal-hml.tjmg.jus.br/portal-tjmg/processos/custas-emolumentos/

2. Lei Estadual nº 15.424/2004, texto atualizado:
https://www.fazenda.mg.gov.br/empresas/legislacao_tributaria/leis/l15424_2004.html

3. Portaria nº 8.664/CGJ/2025, que atualiza as tabelas para 2026:
https://www.sinoregmg.org.br/post/corregedoria-geral-de-justi%C3%A7a-publica-tabelas-de-emolumentos-para-os-servicos-notariais-e-de-registro-no-exercicio-de-2026

4. Fonte secundária para conferência:
https://registrodeimoveisonline.com.br/ferramentas/tabela-de-emolumentos/mg/

## Regras de atualização

1. Identificar a tabela oficial vigente para o exercício solicitado.
2. Extrair todas as faixas de valores do item 5.e.
3. Registrar, para cada faixa:
   - Valor mínimo e máximo;
   - Emolumentos;
   - Taxa de Fiscalização Judiciária (TFJ);
   - Valor final ao usuário, quando publicado.
4. Considerar as alíquotas de ISSQN de 0%, 2%, 3%, 4% e 5%, quando houver dados disponíveis e aplicáveis.
5. Não calcular ISSQN de forma arbitrária. Verificar sua incidência, base de cálculo e forma de composição com os valores oficiais.
6. Conferir os resultados com a fonte secundária, mas nunca substituir os dados oficiais por ela.
7. Verificar regras especiais para valores acima da última faixa, inclusive adicionais previstos nas notas da tabela.
8. Preservar precisão decimal em reais, sem arredondamentos intermediários indevidos.

## Estrutura do JSON

Preservar a estrutura existente sempre que possível, incluindo:

- Ano de vigência;
- Estado;
- Identificação da tabela;
- Identificação do item;
- Faixas de valores;
- Emolumentos;
- TFJ;
- ISSQN;
- Total por alíquota;
- Fontes consultadas;
- Data da atualização;
- Observações e limitações.

## Validações obrigatórias

- Conferir se todas as faixas estão presentes e sem lacunas ou sobreposições.
- Testar valores nos limites inferior e superior de cada faixa.
- Testar valores imediatamente abaixo e acima dos limites.
- Conferir se a soma dos componentes corresponde ao total publicado.
- Validar a regra para valores acima do limite máximo.
- Não inventar valores ausentes.
- Sinalizar divergências entre fontes.
- Não modificar a lógica de cálculo do sistema sem necessidade.

## Importante: base de cálculo

O valor utilizado para enquadramento na faixa deve respeitar os critérios legais de determinação do valor do título para fins de emolumentos. Não presumir que seja sempre o valor do lance ou o valor de avaliação da Caixa.

## Entrega

Atualizar o arquivo `tabela_registro_imoveis_mg_2026_item_5e.json`, mantendo compatibilidade com o sistema atual.

Ao finalizar, apresentar:
1. Arquivo JSON atualizado.
2. Fontes utilizadas e respectivas datas.
3. Diferenças em relação à versão anterior.
4. Testes realizados.
5. Regras que permaneceram sem confirmação oficial.