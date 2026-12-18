import React, { useEffect, useState } from 'react';

const FilterSidebar = ({ filters, filterOptions, onFilter, onStateChange, onCityChange, source, onSourceChange, csvStatusReady }) => {
  const [draft, setDraft] = useState(filters);

  useEffect(() => setDraft(filters), [filters]);

  const update = (key, value) => {
    const next = { ...draft };
    if (value === '') delete next[key];
    else next[key] = value;
    if (key === 'state') {
      delete next.city;
      delete next.neighborhood;
      onStateChange(value);
    }
    if (key === 'city') {
      delete next.neighborhood;
      onCityChange?.(draft.state, value);
    }
    setDraft(next);
  };

  const submit = (event) => {
    event.preventDefault();
    onFilter(draft);
  };

  return (
    <form onSubmit={submit} className="filter-panel">
      <h2 className="filter-title">Filtros de busca</h2>
      <div className="filter-form">
        <div className="field"><label htmlFor="source">Fonte</label>
          <select id="source" value={source} onChange={(e) => onSourceChange(e.target.value)}>
            <option value="api">API</option>
            <option value="csv" disabled={!csvStatusReady}>CSV</option>
          </select></div>

        <div className="field"><label htmlFor="state">Estado</label>
          <select id="state" value={draft.state || ''} onChange={(e) => update('state', e.target.value)}>
            <option value="">Todos</option>
            {filterOptions.states.map((state) => (
              <option key={state.uf} value={state.uf}>{state.nome} ({state.uf})</option>
            ))}
          </select></div>

        <div className="field"><label htmlFor="city">Cidade</label>
          <select id="city" value={draft.city || ''} onChange={(e) => update('city', e.target.value)} disabled={!draft.state}>
            <option value="">Todas</option>
            {filterOptions.cities.map((city) => (
              <option key={city.slug} value={city.slug}>{city.nome}</option>
            ))}
          </select></div>

        <div className="field"><label htmlFor="neighborhood">Bairro</label>
          <select id="neighborhood" value={draft.neighborhood || ''} onChange={(e) => update('neighborhood', e.target.value)} disabled={!draft.city}>
            <option value="">Todos</option>
            {(filterOptions.neighborhoods || []).map((neighborhood) => (
              <option key={neighborhood.slug} value={neighborhood.slug}>{neighborhood.nome} ({neighborhood.total})</option>
            ))}
          </select></div>

        <div className="field"><label htmlFor="propertyType">Tipo de imóvel</label>
          <select id="propertyType" value={draft.propertyType || ''} onChange={(e) => update('propertyType', e.target.value)}>
            <option value="">Todos</option>
            {filterOptions.propertyTypes.map((type) => <option key={type.value} value={type.value}>{type.label}</option>)}
          </select></div>

        <div className="field"><label htmlFor="bedrooms">Quartos (mínimo)</label>
          <input id="bedrooms" type="number" min="0" value={draft.bedrooms || ''} onChange={(e) => update('bedrooms', e.target.value)} /></div>

        <div className="field"><label htmlFor="parkingSpaces">Vagas de garagem (mínimo)</label>
          <input id="parkingSpaces" type="number" min="0" value={draft.parkingSpaces || ''} onChange={(e) => update('parkingSpaces', e.target.value)} /></div>

        <div className="field"><label htmlFor="financing">Financiável</label>
          <select id="financing" value={draft.financing || ''} onChange={(e) => update('financing', e.target.value)}>
            <option value="">Tanto faz</option>
            <option value="1">Somente financiáveis</option>
          </select></div>

        <div className="field"><label htmlFor="auctionType">Modalidade</label>
          <select id="auctionType" value={draft.auctionType || ''} onChange={(e) => update('auctionType', e.target.value)}>
            <option value="">Todas</option>
            {filterOptions.auctionTypes.map((type) => <option key={type.value} value={type.value}>{type.label}</option>)}
          </select></div>

        <div className="field"><label htmlFor="minDiscount">Desconto mínimo (%)</label>
          <input id="minDiscount" type="number" min="0" max="100" step="0.1" value={draft.minDiscount || ''} onChange={(e) => update('minDiscount', e.target.value)} /></div>

        <div className="filter-actions"><button type="submit" className="button button-primary">Aplicar filtros</button></div>
      </div>
    </form>
  );
};

export default FilterSidebar;
