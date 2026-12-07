import React, { useEffect, useState } from 'react';
import { getFilterOptions, getProperties } from '../services/api';
import PropertyGrid from '../components/PropertyGrid';
import Pagination from '../components/Pagination';
import FilterSidebar from '../components/FilterSidebar';

const emptyOptions = { states: [], cities: [], propertyTypes: [], auctionTypes: [] };

const Dashboard = () => {
  const [filters, setFilters] = useState({ state: 'MG', city: 'belo-horizonte' });
  const normalizedCityFilter = String(filters.city || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
  const isBeloHorizonteSelected = normalizedCityFilter.includes('belo horizonte') || normalizedCityFilter === 'bh';
  const [filterOptions, setFilterOptions] = useState(emptyOptions);
  const [result, setResult] = useState({ properties: [], total: 0, page: 1, pageSize: 20 });
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    getFilterOptions('MG').then(setFilterOptions).catch(() => setError('Não foi possível carregar os filtros.'));
  }, []);

  useEffect(() => {
    setLoading(true);
    setError('');
    getProperties({ ...filters, page: result.page, pageSize: 20, sort: 'relevancia' })
      .then(setResult)
      .catch(() => setError('Não foi possível carregar os imóveis.'))
      .finally(() => setLoading(false));
  }, [filters, result.page]);

  const handleStateChange = (state) => {
    setFilterOptions((current) => ({ ...current, cities: [] }));
    if (state) getFilterOptions(state).then(setFilterOptions).catch(() => {});
  };

  const handleFilter = (nextFilters) => {
    setFilters(nextFilters);
    setResult((current) => ({ ...current, page: 1 }));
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
        />
      </aside>
      <main className="content-area">
        <div className="content-header"><div><h2>Imóveis encontrados</h2><span className="result-count">{result.total.toLocaleString('pt-BR')} oportunidades</span></div></div>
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
