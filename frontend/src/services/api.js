const API_BASE_URL = '/api';

export const startMarketAnalysis = async (propertyId, forceRefresh = false) => {
  const refreshQuery = forceRefresh ? '?force_refresh=true' : '';
  const response = await fetch(`${API_BASE_URL}/imovel/${encodeURIComponent(propertyId)}/analise${refreshQuery}`, { method: 'POST' });
  if (!response.ok) throw new Error('Não foi possível iniciar a análise de mercado.');
  return response.json();
};

export const getMarketAnalysis = async (analysisId) => {
  const response = await fetch(`${API_BASE_URL}/analises/${encodeURIComponent(analysisId)}`);
  if (!response.ok) throw new Error('Não foi possível consultar a análise.');
  return response.json();
};

export const getPropertyFinancialData = async (propertyId) => {
  const response = await fetch(`${API_BASE_URL}/imovel/${encodeURIComponent(propertyId)}/dados-financeiros`);
  if (!response.ok) throw new Error('Não foi possível consultar a inscrição imobiliária e o IPTU.');
  return response.json();
};

export const registerPropertyForMarketAnalysis = async (propertyId, property) => {
  const response = await fetch(`${API_BASE_URL}/imovel/${encodeURIComponent(propertyId)}/registro`, {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(property),
  });
  if (!response.ok) throw new Error('Não foi possível registrar o imóvel para análise.');
  return response.json();
};

export const savePropertyFinancialData = async (propertyId, data) => {
  const response = await fetch(`${API_BASE_URL}/imovel/${encodeURIComponent(propertyId)}/dados-financeiros`, {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data),
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    throw new Error(payload.detail || 'Não foi possível salvar a inscrição imobiliária e o IPTU.');
  }
  return response.json();
};

export const startITBIImport = async () => {
  const response = await fetch(`${API_BASE_URL}/itbi/import`, { method: 'POST' });
  if (!response.ok) throw new Error('Não foi possível iniciar a atualização do ITBI.');
  return response.json();
};

export const getITBIImportStatus = async () => {
  const response = await fetch(`${API_BASE_URL}/itbi/import/status`);
  if (!response.ok) throw new Error('Não foi possível consultar a importação do ITBI.');
  return response.json();
};

export const getCsvFileStatus = async () => {
  const response = await fetch(`${API_BASE_URL}/csv/status`);
  if (!response.ok) throw new Error('Não foi possível verificar os arquivos CSV locais.');
  return response.json();
};

const buildQuery = (filters = {}) => {
  const params = new URLSearchParams();
  const mapping = {
    state: 'uf', city: 'cidade', neighborhood: 'bairro', propertyType: 'tipo', bedrooms: 'quartos',
    parkingSpaces: 'vagas', financing: 'financiamento', auctionType: 'modalidade',
    minDiscount: 'descontoMin', minPrice: 'precoMin', maxPrice: 'precoMax',
    page: 'pagina', pageSize: 'limite', sort: 'ordem', source: 'fonte',
  };

  Object.entries(filters).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== '') {
      params.set(mapping[key] || key, value);
    }
  });
  return params;
};

export const getProperties = async (filters = {}) => {
  const response = await fetch(`${API_BASE_URL}/imoveis?${buildQuery(filters)}`);
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    throw new Error(payload.detail || 'Falha ao buscar imóveis');
  }
  const data = await response.json();
  return {
    properties: data.resultados || [],
    total: data.total || 0,
    page: data.pagina || 1,
    pageSize: data.limite || filters.pageSize || 20,
  };
};

export const getProperty = async (id) => {
  const response = await fetch(`${API_BASE_URL}/imovel/${id}`);
  if (!response.ok) throw new Error('Falha ao buscar imóvel');
  return response.json();
};

export const getFilterOptions = async (uf = '', source = 'api', city = '') => {
  const sourceParam = `fonte=${encodeURIComponent(source)}`;
  const statesResponse = await fetch(`${API_BASE_URL}/ufs?${sourceParam}`);
  if (!statesResponse.ok) throw new Error('Falha ao buscar estados');
  const statesData = await statesResponse.json();

  let cities = [];
  let neighborhoods = [];
  if (uf) {
    const citiesResponse = await fetch(`${API_BASE_URL}/cidades/${uf.toLowerCase()}?${sourceParam}`);
    if (!citiesResponse.ok) {
      const payload = await citiesResponse.json().catch(() => ({}));
      throw new Error(payload.detail || 'Falha ao buscar cidades');
    }
    const citiesData = await citiesResponse.json();
    cities = (citiesData.cidades || []).sort((a, b) =>
      a.nome.localeCompare(b.nome, 'pt-BR', { sensitivity: 'base' }),
    );
  }

  if (uf && city) {
    const params = new URLSearchParams({ uf, cidade: city, fonte: source });
    const neighborhoodsResponse = await fetch(`${API_BASE_URL}/bairros?${params}`);
    if (!neighborhoodsResponse.ok) {
      const payload = await neighborhoodsResponse.json().catch(() => ({}));
      throw new Error(payload.detail || 'Falha ao buscar bairros');
    }
    const neighborhoodsData = await neighborhoodsResponse.json();
    neighborhoods = (neighborhoodsData.bairros || []).sort((a, b) =>
      a.nome.localeCompare(b.nome, 'pt-BR', { sensitivity: 'base' }),
    );
  }

  return {
    states: statesData.ufs || [],
    cities,
    neighborhoods,
    propertyTypes: [
      { value: 'apartamento', label: 'Apartamento' }, { value: 'casa', label: 'Casa' },
      { value: 'sobrado', label: 'Sobrado' }, { value: 'terreno', label: 'Terreno' },
      { value: 'predio', label: 'Prédio' }, { value: 'sala-comercial', label: 'Sala comercial' },
      { value: 'loja', label: 'Loja' }, { value: 'galpao', label: 'Galpão' },
      { value: 'comercial', label: 'Comercial' }, { value: 'rural', label: 'Rural' },
      { value: 'outros', label: 'Outros' },
    ],
    auctionTypes: [
      { value: 'leilao-sfi', label: 'Leilão SFI' },
      { value: 'licitacao-aberta', label: 'Licitação aberta' },
      { value: 'venda-direta-online', label: 'Venda direta online' },
      { value: 'venda-online', label: 'Venda online' },
    ],
  };
};

export const scrapeProperties = async () => {
  throw new Error('A atualização é feita automaticamente pela API pública.');
};
