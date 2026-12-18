import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { createPortal } from 'react-dom';
import { getITBIImportStatus, getMarketAnalysis, getPropertyFinancialData, registerPropertyForMarketAnalysis, savePropertyFinancialData, startITBIImport, startMarketAnalysis } from '../services/api';
import { calculateRegistrationCost } from '../utils/registrationCost';

const money = (value, digits = 0) => value == null ? '—' : Number(value).toLocaleString('pt-BR', { style: 'currency', currency: 'BRL', minimumFractionDigits: digits, maximumFractionDigits: digits });
const number = (value, digits = 2) => value == null ? '—' : Number(value).toLocaleString('pt-BR', { maximumFractionDigits: digits });
const date = (value) => value ? new Date(value).toLocaleDateString('pt-BR', { timeZone: 'UTC' }) : '—';
const capitalGainsTax = (gain) => {
  let remaining = Math.max(0, Number(gain) || 0);
  let tax = 0;
  for (const [limit, rate] of [[5000000, 0.15], [5000000, 0.175], [20000000, 0.20], [Infinity, 0.225]]) {
    const taxable = Math.min(remaining, limit);
    tax += taxable * rate;
    remaining -= taxable;
    if (remaining <= 0) break;
  }
  return Math.round((tax + Number.EPSILON) * 100) / 100;
};

const MarketAnalysisDialog = ({ property, isBeloHorizonteSelected, onClose }) => {
  const [analysis, setAnalysis] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [sortBy, setSortBy] = useState('similarity');
  const [importStatus, setImportStatus] = useState('');
  const [view, setView] = useState('summary');
  const [financialDataStatus, setFinancialDataStatus] = useState('checking');
  const [financialData, setFinancialData] = useState({ property_registration_number: '', iptu: '' });
  const [financialDataMissing, setFinancialDataMissing] = useState({ registration: false, iptu: false });
  const [financialDataError, setFinancialDataError] = useState('');
  const [savingFinancialData, setSavingFinancialData] = useState(false);
  const [propertyRegistrationDone, setPropertyRegistrationDone] = useState(false);

  useEffect(() => {
    let cancelled = false;
    registerPropertyForMarketAnalysis(property.id, property)
      .catch(() => {})
      .finally(() => { if (!cancelled) setPropertyRegistrationDone(true); });
    return () => { cancelled = true; };
  }, [property.id]);

  useEffect(() => {
    let cancelled = false;
    const loadFinancialData = async () => {
      try {
        const data = await getPropertyFinancialData(property.id);
        if (cancelled) return;
        const registration = String(data.property_registration_number || '').trim();
        const iptu = data.iptu == null || String(data.iptu).trim() === '' ? '' : String(data.iptu).trim();
        const missing = { registration: !registration, iptu: iptu === '' };
        setFinancialData({ property_registration_number: registration, iptu: String(iptu) });
        setFinancialDataMissing(missing);
        setFinancialDataStatus(missing.registration || missing.iptu ? 'required' : 'ready');
      } catch (requestError) {
        if (!cancelled) {
          const registration = String(property.property_registration_number || property.inscricao_imobiliaria || property.indice_cadastral || '').trim();
          setFinancialData({ property_registration_number: registration, iptu: '' });
          setFinancialDataMissing({ registration: !registration, iptu: true });
          setFinancialDataError(requestError.message || 'Não foi possível carregar os dados financeiros do imóvel.');
          setFinancialDataStatus('error');
        }
      }
    };
    if (propertyRegistrationDone) loadFinancialData();
    return () => { cancelled = true; };
  }, [property.id, propertyRegistrationDone]);

  const runMarketAnalysis = useCallback(async (forceRefresh = false, isCancelled = () => false) => {
    let timer;
    const startedAt = Date.now();
    const maxWaitMs = 15 * 60 * 1000;
    const wait = (ms) => new Promise((resolve) => { timer = window.setTimeout(resolve, ms); });
    setLoading(true);
    setError('');
    try {
      let current = await startMarketAnalysis(property.id, forceRefresh);
      if (isCancelled()) return;
      const analysisId = current.analysis_id;
      if (current.status !== 'completed' && current.status !== 'failed') {
        setAnalysis(current);
        current = await getMarketAnalysis(analysisId);
      }
      while (current.status === 'queued' || current.status === 'running') {
        if (isCancelled()) return;
        if (Date.now() - startedAt >= maxWaitMs) {
          throw new Error('A análise ainda não terminou após 15 minutos. Verifique o worker e tente novamente.');
        }
        setAnalysis(current);
        await wait(1200);
        current = await getMarketAnalysis(analysisId);
      }
      if (isCancelled()) return;
      setAnalysis(current);
      if (current.status === 'failed') setError(current.error || 'A análise falhou.');
    } catch (requestError) {
      if (!isCancelled()) setError(requestError.message || 'Não foi possível iniciar a análise.');
    } finally {
      if (!isCancelled()) setLoading(false);
      window.clearTimeout(timer);
    }
  }, [property.id]);

  useEffect(() => {
    if (!propertyRegistrationDone) return undefined;
    let cancelled = false;
    runMarketAnalysis(false, () => cancelled);
    return () => { cancelled = true; };
  }, [propertyRegistrationDone, runMarketAnalysis]);

  const saveMissingFinancialData = async (event) => {
    event.preventDefault();
    setSavingFinancialData(true);
    setFinancialDataError('');
    try {
      const saved = await savePropertyFinancialData(property.id, {
        property_registration_number: financialData.property_registration_number,
        iptu: financialData.iptu,
      });
      setFinancialData({ property_registration_number: saved.property_registration_number, iptu: String(saved.iptu) });
      setFinancialDataStatus('ready');
    } catch (requestError) {
      setFinancialDataError(requestError.message || 'Não foi possível salvar os dados financeiros do imóvel.');
    } finally {
      setSavingFinancialData(false);
    }
  };

  const retryFinancialDataLookup = async () => {
    setFinancialDataStatus('checking');
    setFinancialDataError('');
    try {
      const data = await getPropertyFinancialData(property.id);
      const registration = String(data.property_registration_number || '').trim();
      const iptu = data.iptu == null || String(data.iptu).trim() === '' ? '' : String(data.iptu).trim();
      const missing = { registration: !registration, iptu: iptu === '' };
      setFinancialData({ property_registration_number: registration, iptu: String(iptu) });
      setFinancialDataMissing(missing);
      setFinancialDataStatus(missing.registration || missing.iptu ? 'required' : 'ready');
    } catch (requestError) {
      const registration = String(property.property_registration_number || property.inscricao_imobiliaria || property.indice_cadastral || '').trim();
      setFinancialData({ property_registration_number: registration, iptu: '' });
      setFinancialDataMissing({ registration: !registration, iptu: true });
      setFinancialDataError(requestError.message || 'Não foi possível carregar os dados financeiros do imóvel.');
      setFinancialDataStatus('error');
    }
  };

  const refreshITBIAnalysis = () => {
    setView('itbi-details');
    setAnalysis(null);
    runMarketAnalysis(true);
  };

  useEffect(() => {
    const closeOnEscape = (event) => { if (event.key === 'Escape') onClose(); };
    window.addEventListener('keydown', closeOnEscape);
    return () => window.removeEventListener('keydown', closeOnEscape);
  }, [onClose]);

  const result = analysis?.result;
  const normalize = (value) => String(value || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
  const modality = normalize(result?.subject?.auction_modality || property.modalidade || property.modality);
  const auctionPrice = result?.subject?.auction_price ?? property.preco ?? property.minimum_sale_value;
  const hasAuctioneerFee = (/\bsfi\b/.test(modality) || modality.includes('licitacao aberta')) && auctionPrice != null;
  const hasItbiEstimate = isBeloHorizonteSelected;
  const registrationCost = calculateRegistrationCost(auctionPrice, '5%');
  const appraisalValue = result?.subject?.appraisal_value ?? property.avaliacao ?? property.appraisal_value;
  const marketEstimateValue = result?.estimated_value?.weighted ?? null;
  const iptuValue = financialData.iptu === '' ? null : Number(financialData.iptu);
  const renovationCost = auctionPrice == null ? null : Number(auctionPrice) * 0.05;
  const saleBrokerage = appraisalValue == null ? null : Number(appraisalValue) * 0.05;
  const incomeTaxBaseReady = appraisalValue != null && auctionPrice != null && (!hasItbiEstimate || registrationCost != null);
  const incomeTaxBase = incomeTaxBaseReady ? Math.max(0, Number(appraisalValue)
    - Number(auctionPrice)
    - (hasItbiEstimate ? Number(auctionPrice) * 0.03 : 0)
    - (hasItbiEstimate ? registrationCost : 0)
    - renovationCost
    - saleBrokerage) : null;
  const incomeTax = incomeTaxBase == null ? null : capitalGainsTax(incomeTaxBase);
  const financialDebits = [
    { label: 'Valor do lance', amount: auctionPrice == null ? null : Number(auctionPrice) },
    hasItbiEstimate && { label: 'ITBI (3% sobre o valor do lance)', amount: auctionPrice == null ? null : Number(auctionPrice) * 0.03 },
    hasAuctioneerFee && { label: 'Comissão do leiloeiro (5% do valor do lance)', amount: Number(auctionPrice) * 0.05 },
    hasItbiEstimate && { label: 'Registro em cartório (ISSQN 5%)', amount: registrationCost },
    { label: 'IPTU atualizado (não deduzido do cálculo do IR)', amount: iptuValue, fractionDigits: 2 },
    { label: 'Reforma (estimativa de 5% do lance; dedutível com comprovação)', amount: renovationCost },
    { label: 'Desocupação', amount: 5000 },
    { label: 'Corretagem na venda (5% do valor de avaliação)', amount: saleBrokerage },
  ].filter(Boolean);
  const knownDebitsTotal = financialDebits.reduce((total, debit) => total + (Number.isFinite(debit.amount) ? debit.amount : 0), 0)
    + (Number.isFinite(incomeTax) ? incomeTax : 0);
  const appraisalBalance = appraisalValue == null ? null : Number(appraisalValue) - knownDebitsTotal;
  const hasPendingDebit = financialDebits.some((debit) => debit.amount == null) || incomeTax == null;
  const appraisalRoeInputsReady = appraisalValue != null && incomeTax != null
    && financialDebits.every((debit) => debit.amount != null && Number.isFinite(Number(debit.amount)));
  const appraisalInvestedCapital = appraisalRoeInputsReady
    ? financialDebits.reduce((total, debit) => total + Number(debit.amount), 0)
    : null;
  const appraisalRoe = appraisalInvestedCapital > 0
    ? ((Number(appraisalValue) - appraisalInvestedCapital - Number(incomeTax)) / appraisalInvestedCapital) * 100
    : null;
  const appraisalFinancialStatement = <section className="analysis-financial-statement" aria-label="Extrato financeiro baseado na avaliação Caixa">
    <h3>Extrato: avaliação Caixa</h3>
    <div className="analysis-financial-line is-balance"><span>ROE estimado sobre capital investido</span><strong>{appraisalRoe == null ? 'Aguardando valores' : `${number(appraisalRoe)}%`}</strong></div>
    <div className="analysis-financial-line is-credit"><span>Valor de avaliação Caixa</span><strong>{money(appraisalValue)}</strong></div>
    {financialDebits.map((debit) => <div className="analysis-financial-line is-debit" key={debit.label}>
      <span>{debit.label}</span><strong>{debit.amount == null ? (debit.label.startsWith('IPTU') ? 'Informe o IPTU' : 'Aguardando valor do lance') : money(-debit.amount, debit.fractionDigits || 0)}</strong>
    </div>)}
    <div className="analysis-financial-line is-tax-base"><span>Base estimada do ganho de capital (avaliação menos lance, ITBI, registro, reforma e corretagem)</span><strong>{money(incomeTaxBase)}</strong></div>
    <div className="analysis-financial-line is-debit"><span>Imposto de renda estimado sobre ganho de capital (reforma deduzida mediante comprovação)</span><strong>{incomeTax == null ? 'Aguardando valores' : money(-incomeTax)}</strong></div>
    <div className={`analysis-financial-line is-balance${appraisalBalance != null && appraisalBalance < 0 ? ' is-negative' : ''}`}><span>Saldo provisório após despesas listadas</span><strong>{appraisalBalance == null ? 'Aguardando avaliação Caixa' : money(appraisalBalance)}</strong></div>
    {hasPendingDebit && <small>O saldo não inclui despesas cujo valor do lance ainda não está disponível.</small>}
  </section>;
  const marketSaleBrokerage = marketEstimateValue == null ? null : Number(marketEstimateValue) * 0.05;
  const marketIncomeTaxBaseReady = marketEstimateValue != null && auctionPrice != null && (!hasItbiEstimate || registrationCost != null);
  const marketIncomeTaxBase = marketIncomeTaxBaseReady ? Math.max(0, Number(marketEstimateValue)
    - Number(auctionPrice)
    - (hasItbiEstimate ? Number(auctionPrice) * 0.03 : 0)
    - (hasItbiEstimate ? registrationCost : 0)
    - renovationCost
    - marketSaleBrokerage) : null;
  const marketIncomeTax = marketIncomeTaxBase == null ? null : capitalGainsTax(marketIncomeTaxBase);
  const marketFinancialDebits = [
    { label: 'Valor do lance', amount: auctionPrice == null ? null : Number(auctionPrice) },
    hasItbiEstimate && { label: 'ITBI (3% sobre o valor do lance)', amount: auctionPrice == null ? null : Number(auctionPrice) * 0.03 },
    hasAuctioneerFee && { label: 'Comissão do leiloeiro (5% do valor do lance)', amount: Number(auctionPrice) * 0.05 },
    hasItbiEstimate && { label: 'Registro em cartório (ISSQN 5%)', amount: registrationCost },
    { label: 'IPTU atualizado (não deduzido do cálculo do IR)', amount: iptuValue, fractionDigits: 2 },
    { label: 'Reforma (estimativa de 5% do lance; dedutível com comprovação)', amount: renovationCost },
    { label: 'Desocupação', amount: 5000 },
    { label: 'Corretagem na venda (5% da estimativa de mercado)', amount: marketSaleBrokerage },
  ].filter(Boolean);
  const marketKnownDebitsTotal = marketFinancialDebits.reduce((total, debit) => total + (Number.isFinite(debit.amount) ? debit.amount : 0), 0)
    + (Number.isFinite(marketIncomeTax) ? marketIncomeTax : 0);
  const marketBalance = marketEstimateValue == null ? null : Number(marketEstimateValue) - marketKnownDebitsTotal;
  const roiInputsReady = marketEstimateValue != null && marketIncomeTax != null
    && marketFinancialDebits.every((debit) => debit.amount != null && Number.isFinite(Number(debit.amount)));
  const investedCapital = roiInputsReady
    ? marketFinancialDebits.reduce((total, debit) => total + Number(debit.amount), 0)
    : null;
  const netProfit = investedCapital != null
    ? Number(marketEstimateValue) - investedCapital - Number(marketIncomeTax)
    : null;
  const financialRoi = investedCapital > 0 ? (netProfit / investedCapital) * 100 : null;
  const marketRoe = financialRoi;
  const marketHasPendingDebit = marketFinancialDebits.some((debit) => debit.amount == null) || marketIncomeTax == null;
  const marketFinancialStatement = <section className="analysis-financial-statement" aria-label="Extrato financeiro baseado na estimativa de mercado">
    <h3>Extrato: estimativa de mercado</h3>
    <div className="analysis-financial-line is-balance"><span>ROE estimado sobre capital investido</span><strong>{marketRoe == null ? 'Aguardando valores' : `${number(marketRoe)}%`}</strong></div>
    <div className="analysis-financial-line is-credit"><span>Estimativa de mercado pela média ponderada</span><strong>{money(marketEstimateValue)}</strong></div>
    {marketFinancialDebits.map((debit) => <div className="analysis-financial-line is-debit" key={debit.label}>
      <span>{debit.label}</span><strong>{debit.amount == null ? (debit.label.startsWith('IPTU') ? 'Informe o IPTU' : 'Aguardando valor do lance') : money(-debit.amount, debit.fractionDigits || 0)}</strong>
    </div>)}
    <div className="analysis-financial-line is-tax-base"><span>Base estimada do ganho de capital (estimativa de mercado menos lance, ITBI, registro, reforma e corretagem)</span><strong>{money(marketIncomeTaxBase)}</strong></div>
    <div className="analysis-financial-line is-debit"><span>Imposto de renda estimado sobre ganho de capital (reforma deduzida mediante comprovação)</span><strong>{marketIncomeTax == null ? 'Aguardando valores' : money(-marketIncomeTax)}</strong></div>
    <div className={`analysis-financial-line is-balance${marketBalance != null && marketBalance < 0 ? ' is-negative' : ''}`}><span>Saldo provisório após despesas listadas</span><strong>{marketBalance == null ? 'Aguardando estimativa de mercado' : money(marketBalance)}</strong></div>
    {marketHasPendingDebit && <small>O saldo não inclui despesas cujo valor ainda não está disponível.</small>}
  </section>;
  const financialStatement = <div className="analysis-financial-scenarios">
    {appraisalFinancialStatement}
    {marketFinancialStatement}
  </div>;
  const comparables = useMemo(() => {
    const items = [...(result?.comparables || [])];
    if (sortBy === 'distance') items.sort((a, b) => (a.distance_km ?? Infinity) - (b.distance_km ?? Infinity));
    else if (sortBy === 'date') items.sort((a, b) => String(b.transaction_date || '').localeCompare(String(a.transaction_date || '')));
    else if (sortBy === 'weight') items.sort((a, b) => Number(b.normalized_weight) - Number(a.normalized_weight));
    else items.sort((a, b) => Number(b.similarity_score) - Number(a.similarity_score));
    return items;
  }, [result, sortBy]);

  const updateITBI = async () => {
    setImportStatus('Iniciando atualização incremental…');
    try {
      await startITBIImport();
      for (let attempt = 0; attempt < 600; attempt += 1) {
        await new Promise((resolve) => window.setTimeout(resolve, 1500));
        const status = await getITBIImportStatus();
        const running = status.running || status.resources?.some((resource) => resource.status === 'running');
        if (!running) {
          const failed = status.resources?.find((resource) => resource.status === 'failed');
          setImportStatus(failed ? `Importação falhou: ${failed.error || 'erro na fonte'}` : 'Atualização do ITBI concluída. Feche e abra a análise para recalcular.');
          return;
        }
        const active = status.resources?.find((resource) => resource.status === 'running');
        setImportStatus(active ? `Importando ${active.resource_name || active.reference_month || 'recurso'}…` : 'Atualizando base pública…');
      }
      setImportStatus('A importação continua em andamento; consulte o status novamente em instantes.');
    } catch (requestError) {
      setImportStatus(requestError.message || 'Falha ao atualizar o ITBI.');
    }
  };

  return createPortal(
    <div className="history-overlay analysis-overlay" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
      <section className="history-dialog analysis-dialog" role="dialog" aria-modal="true" aria-labelledby={`analysis-title-${property.id}`}>
        <header className="history-header">
          <div><h2 id={`analysis-title-${property.id}`}>Análise de mercado</h2><p className="analysis-subtitle">Transações efetivas do ITBI de Belo Horizonte</p></div>
          <button type="button" className="history-close" aria-label={view !== 'summary' ? 'Voltar para a análise' : 'Fechar análise'} onClick={view !== 'summary' ? () => setView('summary') : onClose}>×</button>
        </header>

        {financialDataStatus === 'checking' && <p className="history-state" role="status">Consultando no cadastro a inscrição imobiliária e o IPTU…</p>}
        {financialDataStatus === 'error' && <div className="history-state history-error" role="alert">
          <p>{financialDataError}</p>
          <button type="button" className="analysis-refresh" onClick={retryFinancialDataLookup}>Tentar novamente</button>
        </div>}
        {(financialDataStatus === 'required' || financialDataStatus === 'error') && <form className="analysis-property-financial-form" onSubmit={saveMissingFinancialData}>
          <p>Não encontrei todos esses dados no cadastro do imóvel. Informe o que está faltando para continuar; os valores serão salvos no MongoDB.</p>
          <label>Inscrição imobiliária / índice cadastral
            <input type="text" value={financialData.property_registration_number} onChange={(event) => setFinancialData((current) => ({ ...current, property_registration_number: event.target.value }))} readOnly={!financialDataMissing.registration} required maxLength={100} />
          </label>
          <label>IPTU atualizado (R$)
            <input type="number" value={financialData.iptu} onChange={(event) => setFinancialData((current) => ({ ...current, iptu: event.target.value }))} readOnly={!financialDataMissing.iptu} required min="0" step="0.01" />
          </label>
          {financialDataError && <p className="history-error" role="alert">{financialDataError}</p>}
          <button type="submit" className="analysis-refresh" disabled={savingFinancialData}>{savingFinancialData ? 'Salvando…' : 'Salvar e continuar'}</button>
        </form>}

        {(loading || analysis?.status === 'running' || analysis?.status === 'queued') && (
          <div className="analysis-progress" role="status"><span className="analysis-spinner" />
            <div><strong>{analysis?.progress || 'Iniciando análise…'}</strong><p>O processamento ocorre no backend. Você pode aguardar nesta janela.</p></div>
          </div>
        )}
        {error && <p className="history-state history-error" role="alert">{error}</p>}
        {!result && <div className="analysis-content">
          {view === 'summary' ? <section className="analysis-viability-card">
            <strong>Viabilidade financeira: {financialRoi == null ? 'Aguardando dados' : `${number(financialRoi, 2)}%`}</strong>
            <button type="button" className="analysis-refresh" onClick={() => setView('financial-details')}>Detalhes da viabilidade</button>
          </section> : view === 'financial-details' ? <>
            {financialStatement}
          </> : null}
        </div>}

        {result && (
          <div className="analysis-content">
            {view === 'summary' ? <>
              <section className="analysis-result-card">
                <div className="analysis-result-main">
                  <span>Estimativa de mercado pela média ponderada</span>
                  <strong>{money(result.estimated_value?.weighted)}</strong>
                </div>
                {!result.primary_geographic_group && <p className="analysis-empty" role="status">Dados insuficientes para estimar o valor de mercado com confiabilidade.</p>}
                <button type="button" className="analysis-refresh" onClick={refreshITBIAnalysis}>Detalhes do ITBI</button>
              </section>
              <section className="analysis-viability-card">
                <strong>Viabilidade financeira: {financialRoi == null ? 'Aguardando dados' : `${number(financialRoi, 2)}%`}</strong>
                <button type="button" className="analysis-refresh" onClick={() => setView('financial-details')}>Detalhes da viabilidade</button>
              </section>
            </> : view === 'financial-details' ? <>
              {financialStatement}
            </> : <>
            <section className="analysis-summary analysis-summary-primary">
              <div><span>Estimativa de mercado pela média ponderada</span><strong>{money(result.estimated_value?.weighted)}</strong><small>{result.primary_geographic_group || 'Sem grupo geográfico suficiente'} · {result.statistics?.count || 0} comparáveis · confiabilidade {result.confidence?.level || 'baixa'}</small></div>
              <div><span>Preço ponderado por m²</span><strong>{money(result.estimated_value?.weighted_price_per_sqm)}</strong><small>Pesos por similaridade, normalizados</small></div>
              <div><span>Faixa estimada</span><strong>{money(result.estimated_value?.range?.low)} – {money(result.estimated_value?.range?.high)}</strong><small>Percentis 10 a 90 do grupo principal</small></div>
            </section>
            {!result.primary_geographic_group && <p className="analysis-empty" role="status">Dados insuficientes para estimar o valor de mercado com confiabilidade. A amostra geral aparece apenas como referência e não entra na estimativa principal.</p>}

            <section className="analysis-section analysis-geographic-groups">
              <h3>Amostras por nível geográfico</h3>
              <div className="analysis-group-grid">{Object.entries(result.criteria?.geographic_groups || {}).map(([key, group]) => <article className={key === result.primary_geographic_group ? 'analysis-group-card is-primary' : 'analysis-group-card'} key={key}>
                <strong>{({same_neighborhood: 'Mesmo bairro', nearby: 'Bairros próximos na mesma regional', expanded_region: 'Região ampliada na mesma regional', city_reference: 'Mesma regional · referência'})[key] || key}</strong>
                <span>{group.count} transações · {group.distinct_buildings} edifícios</span>
                <span>Ponderado: {money(group.weighted_estimated_value)}</span>
                <span>Mediana: {money(group.median_estimated_value)}</span>
                <span>Distância média: {group.average_distance_km == null ? 'indisponível' : `${number(group.average_distance_km)} km`}</span>
                <span>Janela: {group.transaction_period_years} anos · confiança {group.quality?.level}</span>
                {group.search_status === 'not_searched_local_sample_sufficient' && <small>Amostra do mesmo bairro suficiente; expansão não foi necessária.</small>}
                {key === 'city_reference' && <small>Não participa da estimativa principal.</small>}
              </article>)}</div>
            </section>

            <section className="analysis-subject">
              <div><strong>Imóvel analisado</strong><p>{result.subject?.address || 'Endereço não informado'} · {result.subject?.neighborhood || 'Bairro não informado'}</p></div>
              <div><strong>Área usada</strong><p>{result.subject?.private_area ? `${number(result.subject.private_area)} m² privativos` : 'Área privativa indisponível'}</p></div>
              <div><strong>Avaliação Caixa</strong><p>{money(result.subject?.appraisal_value)}</p></div>
              <div><strong>Preço do leilão</strong><p>{money(result.subject?.auction_price)}</p></div>
              <div><strong>Comparáveis</strong><p>{result.statistics?.count || 0} transações válidas · janela de {result.statistics?.transaction_period_years || '—'} anos</p></div>
              <span className={`analysis-confidence confidence-${result.confidence?.level || 'baixa'}`}>Confiabilidade {result.confidence?.level || 'baixa'}</span>
            </section>

            <div className="analysis-stat-grid">
              <div><span>Valor declarado médio dos comparáveis</span><strong>{money(result.statistics?.mean_comparable_declared_value)}</strong><small>Preço total médio das transações selecionadas</small></div>
              <div><span>Valor declarado ponderado dos comparáveis</span><strong>{money(result.statistics?.weighted_comparable_declared_value)}</strong><small>Não é a estimativa do imóvel; as áreas dos comparáveis variam</small></div>
              <div><span>Média por m²</span><strong>{money(result.statistics?.mean_price_per_sqm)}</strong></div>
              <div><span>Mediana por m²</span><strong>{money(result.statistics?.median_price_per_sqm)}</strong></div>
              <div><span>Menor por m²</span><strong>{money(result.statistics?.min_price_per_sqm)}</strong></div>
              <div><span>Maior por m²</span><strong>{money(result.statistics?.max_price_per_sqm)}</strong></div>
              <div><span>Desvio padrão por m²</span><strong>{money(result.statistics?.standard_deviation_price_per_sqm)}</strong></div>
            </div>

            <section className="analysis-section">
              <div className="analysis-section-heading"><h3>Transações usadas na estimativa principal</h3>
                <label>Ordenar por <select value={sortBy} onChange={(event) => setSortBy(event.target.value)}><option value="similarity">Maior similaridade</option><option value="distance">Menor distância</option><option value="date">Data mais recente</option><option value="weight">Maior peso</option></select></label>
              </div>
              {comparables.length ? <div className="history-table-wrap"><table className="history-table analysis-table">
                <thead><tr><th>Endereço / edifício</th><th>Bairro</th><th>Data</th><th>Área</th><th>Valor declarado</th><th>Base de cálculo</th><th>Distância</th><th>Similaridade</th><th>Peso</th><th>Valor/m²</th></tr></thead>
                <tbody>{comparables.map((item) => <tr key={item.fingerprint}>
                  <td>{item.address || '—'}<small className="analysis-building-id">{item.building_id}</small></td><td>{item.neighborhood || '—'}<span className="analysis-zone-badge">{({same_neighborhood: 'Mesmo bairro', nearby: 'Próximo', expanded_region: 'Região ampliada'})[item.geographic_tier] || 'Referência'}</span></td>
                  <td>{date(item.transaction_date)}</td><td>{number(item.area_sqm)} m²</td><td>{money(item.declared_value)}</td><td>{money(item.tax_base_value)}</td><td>{item.distance_km == null ? '—' : `${number(item.distance_km)} km`}</td><td>{number(item.similarity_score, 1)}/100<details><summary>Fatores</summary><ul>{Object.entries(item.similarity_components || {}).map(([key, score]) => <li key={key}>{key}: {number(Number(score) * 100, 1)}% × {number(Number(item.effective_similarity_weights?.[key]) * 100, 1)}%</li>)}</ul></details></td><td>{number(Number(item.normalized_weight) * 100, 2)}%</td><td>{money(item.price_per_sqm)}</td>
                </tr>)}</tbody>
              </table></div> : <p className="analysis-empty">Não foram encontrados comparáveis válidos para esta área, tipo e região.</p>}
            </section>

            {!!result.reference_comparables?.length && <details className="analysis-details"><summary>Outros bairros da mesma regional — referência ({result.criteria?.geographic_groups?.city_reference?.count || 0})</summary>
              <p>Estes registros pertencem ao mesmo grupo regional, mas não entram na estimativa principal porque a proximidade geográfica não foi comprovada.</p>
              <div className="history-table-wrap"><table className="history-table analysis-table"><thead><tr><th>Endereço</th><th>Bairro</th><th>Data</th><th>Área</th><th>Declarado</th><th>Preço/m²</th><th>Similaridade</th></tr></thead>
                <tbody>{result.reference_comparables.map((item) => <tr key={item.fingerprint}><td>{item.address || '—'}</td><td>{item.neighborhood || '—'}</td><td>{date(item.transaction_date)}</td><td>{number(item.area_sqm)} m²</td><td>{money(item.declared_value)}</td><td>{money(item.price_per_sqm)}</td><td>{number(item.similarity_score, 1)}/100</td></tr>)}</tbody>
              </table></div>
            </details>}

            <details className="analysis-details" open><summary>Como a estimativa foi calculada</summary>
              <p><strong>Seleção:</strong> tipo {result.criteria?.property_type || 'não identificado'}; bairro primeiro, faixas progressivas de área ±20%, ±30%, ±40%; janela de {result.statistics?.transaction_period_years || '—'} anos; até {result.criteria?.max_comparables_per_group || 20} transações por grupo.</p>
              <p><strong>Regional:</strong> {result.criteria?.regional_code ? `${result.criteria.regional_code} · ${result.criteria.regional_name}` : 'não identificada'}; {result.criteria?.regional_filter_explanation}</p>
              <p><strong>Geografia:</strong> {result.criteria?.expansion_explanation} Grupo principal: {result.primary_geographic_group || 'nenhum; dados insuficientes'}.</p>
              <p><strong>Pontuação:</strong> localização {result.criteria?.similarity_weights?.location}%, área {result.criteria?.similarity_weights?.area}%, recência {result.criteria?.similarity_weights?.recency}%, construção {result.criteria?.similarity_weights?.construction}%. Pesos de campos ausentes são redistribuídos entre os disponíveis.</p>
              <p><strong>Concentração:</strong> {result.criteria?.building_weight_policy}</p>
              <p><strong>Fórmula:</strong> {result.criteria?.weighting_formula}</p>
              <p><strong>Média ponderada:</strong> {money(result.statistics?.weighted_price_per_sqm)}/m² × {number(result.subject?.private_area)} m² = {money(result.estimated_value?.weighted)}. Os valores declarados totais dos comparáveis ({money(result.statistics?.mean_comparable_declared_value)} em média) não são a estimativa do imóvel, pois os comparáveis têm áreas diferentes. A mediana ({money(result.estimated_value?.by_median)}) e a média simples ({money(result.estimated_value?.by_mean)}) são indicadores secundários.</p>
              <p><strong>Dados:</strong> {result.criteria?.candidates_found || 0} registros consultados; {result.criteria?.valid_comparables_used || 0} usados. Descartes: {JSON.stringify(result.criteria?.discarded_by_reason || {})}.</p>
              {result.criteria?.discarded_examples?.length > 0 && <div className="analysis-exclusions"><strong>Exemplos de descartes (até 100):</strong><ul>{result.criteria.discarded_examples.slice(0, 100).map((item, index) => <li key={`${item.address}-${index}`}>{item.address || 'Endereço indisponível'} · {item.neighborhood || 'bairro não informado'} · {date(item.transaction_date)} — {item.reason}</li>)}</ul></div>}
              <p><strong>Confiança {result.confidence?.level}:</strong> {result.confidence?.basis}</p>
              <p><strong>Campos ausentes na Caixa:</strong> {result.missing_characteristics?.length ? result.missing_characteristics.join(', ') : 'nenhum dos campos principais'}.</p>
              {(result.limitations || []).map((limitation) => <p key={limitation}>• {limitation}</p>)}
              <p><strong>Geocodificação:</strong> {result.criteria?.geocoding?.explanation} Endereços sem coordenadas confiáveis não entram nos grupos de proximidade. Dados © <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">OpenStreetMap</a>.</p>
              <p><strong>Base ITBI atualizada:</strong> {date(result.data_updated_at)}. Valores nominais, sem correção monetária; a data representa quitação do ITBI, não necessariamente a negociação.</p>
            </details>
            {result.comparables?.some((item) => item.tax_base_value != null) && <p className="analysis-tax-note">O valor base de cálculo aparece em coluna separada e não entra no cálculo da estimativa.</p>}
            <button type="button" className="analysis-refresh" onClick={updateITBI}>Atualizar dados públicos do ITBI</button>
            {importStatus && <p className="analysis-import-status" role="status">{importStatus}</p>}
            </>}
          </div>
        )}
      </section>
    </div>, document.body,
  );
};

export default MarketAnalysisDialog;
