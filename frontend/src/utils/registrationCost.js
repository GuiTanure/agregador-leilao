import registrationTable from '../data/tabela_registro_imoveis_mg_2026_item_5e.json';

const roundCurrency = (value) => Math.round((value + Number.EPSILON) * 100) / 100;

export const calculateRegistrationCost = (titleValue, issqnRate = '2%') => {
  const value = Number(titleValue);
  if (!Number.isFinite(value) || value <= 0) return null;

  const faixa = registrationTable.faixas.find((item) =>
    value > item.minimo_exclusivo && value <= item.maximo_inclusivo
  );
  if (faixa) return Number(faixa.total[issqnRate]);

  const lastFaixa = registrationTable.faixas[registrationTable.faixas.length - 1];
  if (value <= lastFaixa.maximo_inclusivo) return Number(lastFaixa.total[issqnRate]);

  const additionalBands = Math.ceil((value - lastFaixa.maximo_inclusivo) / 500000);
  if (additionalBands > 100) return null;

  const extra = registrationTable.acima_de_3700000;
  const extraEmoluments = extra.acrescimo_emolumentos_primeira_faixa
    + Math.max(0, additionalBands - 1) * extra.acrescimo_emolumentos_faixas_subsequentes;
  const issqnPercent = Number.parseFloat(issqnRate) / 100;
  const extraIssqn = extraEmoluments * issqnPercent;
  return roundCurrency(
    Number(lastFaixa.total[issqnRate])
    + extraEmoluments
    + additionalBands * extra.tfj_registro_faixa_adicional
    + extraIssqn
  );
};
