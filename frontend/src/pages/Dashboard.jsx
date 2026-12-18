import React, { useEffect, useState } from 'react';
import { getCsvFileStatus, getFilterOptions, getProperties } from '../services/api';
import PropertyGrid from '../components/PropertyGrid';
import Pagination from '../components/Pagination';
import FilterSidebar from '../components/FilterSidebar';

const emptyOptions = { states: [], cities: [], neighborhoods: [], propertyTypes: [], auctionTypes: [] };
const caixaCsvUrl = (uf) => `https://venda-imoveis.caixa.gov.br/listaweb/Lista_imoveis_${String(uf || 'MG').toUpperCase()}.csv`;

const Dashboard = () => {
  const [filters, setFilters] = useState({ state: 'MG', city: 'belo-horizonte' });
  const [source, setSource] = useState('api');
  const normalizedCityFilter = String(filters.city || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
  const isBeloHorizonteSelected = normalizedCityFilter.includes('belo horizonte') || normalizedCityFilter === 'bh';
  const [filterOptions, setFilterOptions] = useState(emptyOptions);
  const [result, setResult] = useState({ properties: [], total: 0, page: 1, pageSize: 20 });
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [csvStatus, setCsvStatus] = useState(null);
  const [sortOrder, setSortOrder] = useState('preco-menor');

  const refreshCsvStatus = () => getCsvFileStatus().then(setCsvStatus).catch(() => setCsvStatus({ ufs: {} }));

  useEffect(() => {
    refreshCsvStatus();
    const onFocus = () => refreshCsvStatus();
    window.addEventListener('focus', onFocus);
    return () => window.removeEventListener('focus', onFocus);
  }, []);

  useEffect(() => {
    getFilterOptions(filters.state || '', source, filters.city || '').then(setFilterOptions).catch(() => setError('Não foi possível carregar os filtros.'));
  }, [filters.state, filters.city, source]);

  useEffect(() => {
    setLoading(true);
    setError('');
    getProperties({ ...filters, source, page: result.page, pageSize: 20, sort: sortOrder })
      .then(setResult)
      .catch((requestError) => setError(requestError.message || 'Não foi possível carregar os imóveis.'))
      .finally(() => setLoading(false));
  }, [filters, result.page, source, sortOrder]);

  const handleStateChange = (state) => {
    setFilterOptions((current) => ({ ...current, cities: [], neighborhoods: [] }));
    const selectedFile = csvStatus?.ufs?.[String(state || '').toUpperCase()];
    if (source === 'csv' && state && selectedFile && !selectedFile.is_current) {
      window.open(caixaCsvUrl(state), '_blank', 'noopener,noreferrer');
    }
    if (state) {
      getFilterOptions(state, source)
        .then(setFilterOptions)
        .catch((requestError) => setError(requestError.message || 'Não foi possível carregar as cidades.'));
    }
  };

  const handleCityChange = (state, city) => {
    setFilterOptions((current) => ({ ...current, neighborhoods: [] }));
    if (!state || !city) {
      return;
    }
    getFilterOptions(state, source, city).then(setFilterOptions).catch((requestError) => setError(requestError.message || 'Não foi possível carregar os bairros.'));
  };

  const handleSourceChange = (nextSource) => {
    const uf = String(filters.state || 'MG').toUpperCase();
    const selectedFile = csvStatus?.ufs?.[uf];
    if (nextSource === 'csv' && selectedFile && !selectedFile.is_current) {
      window.open(caixaCsvUrl(uf), '_blank', 'noopener,noreferrer');
    }
    setSource(nextSource);
    setFilters((current) => { const next = { ...current }; delete next.neighborhood; return next; });
    setResult((current) => ({ ...current, page: 1 }));
  };

  const handleFilter = (nextFilters) => {
    setFilters(nextFilters);
    setResult((current) => ({ ...current, page: 1 }));
    if (source === 'csv') {
      getFilterOptions(nextFilters.state || '', source, nextFilters.city || '').then(setFilterOptions).catch(() => {});
      refreshCsvStatus();
    }
  };

  return (
    <div className="app-shell">
      <header className="topbar"><div className="topbar-inner">
        <h1>Agregador de imóveis de leilão</h1>
        <p>Encontre oportunidades por localização, tipo e condições de compra.</p>
      </div></header>
      <div className="page-layout">
      <aside>
        <FilterSidebar
          filters={filters}
          filterOptions={filterOptions}
          onFilter={handleFilter}
          onStateChange={handleStateChange}
          onCityChange={handleCityChange}
          source={source}
          onSourceChange={handleSourceChange}
          csvStatusReady={Object.keys(csvStatus?.ufs || {}).length > 0}
        />
      </aside>
      <main className="content-area">
        <div className="content-header">
          <div><h2>Imóveis encontrados</h2><span className="result-count">{result.total.toLocaleString('pt-BR')} oportunidades</span></div>
          <label className="results-sort">Ordenar por
            <select value={sortOrder} onChange={(event) => {
              setSortOrder(event.target.value);
              setResult((current) => ({ ...current, page: 1 }));
            }}>
              <option value="preco-menor">Menor valor</option>
              <option value="preco-maior">Maior valor</option>
              <option value="desconto">Maior desconto</option>
              <option value="data-leilao">Próximo leilão</option>
            </select>
          </label>
        </div>
        {error && <p className="error-message">{error}</p>}
        {loading ? <p className="loading-message">Carregando imóveis...</p> : <PropertyGrid properties={result.properties} isBeloHorizonteSelected={isBeloHorizonteSelected} />}
        <Pagination
          currentPage={result.page}
          totalPages={Math.max(1, Math.ceil(result.total / result.pageSize))}
          onPageChange={(page) => setResult((current) => ({ ...current, page }))}
        />
      </main></div>
    </div>
  );
};

export default Dashboard;
