import React, { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import { getPropertyHistory } from '../services/historyApi';
import MarketAnalysisDialog from './MarketAnalysisDialog';

const money = (value) => {
  if (value == null || value === '') return '—';
  const amount = Number(value);
  return Number.isFinite(amount) ? amount.toLocaleString('pt-BR', { style: 'currency', currency: 'BRL' }) : '—';
};

const formatDate = (value) => {
  if (!value) return 'Data não informada';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleDateString('pt-BR', { timeZone: 'UTC' });
};

const PropertyCard = ({ property = {}, isBeloHorizonteSelected }) => {
  const [imageFailed, setImageFailed] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [history, setHistory] = useState([]);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyLoadingMessage, setHistoryLoadingMessage] = useState('Carregando histórico...');
  const [historyError, setHistoryError] = useState('');
  const [nextAuction, setNextAuction] = useState(() => property.nextAuctionDate ? {
    date: property.nextAuctionDate,
    round: property.nextAuctionRound,
    time: property.nextAuctionTime,
  } : null);
  const [analysisOpen, setAnalysisOpen] = useState(false);
  const officialUrl = property.linkOficial || property.url;
  const imageUrl = property.imageProxyUrl || property.imageUrl;

  useEffect(() => {
    setNextAuction(property.nextAuctionDate ? {
      date: property.nextAuctionDate,
      round: property.nextAuctionRound,
      time: property.nextAuctionTime,
    } : null);
  }, [property.nextAuctionDate, property.nextAuctionRound, property.nextAuctionTime]);

  useEffect(() => {
    if (!historyOpen) return undefined;
    const closeOnEscape = (event) => { if (event.key === 'Escape') setHistoryOpen(false); };
    window.addEventListener('keydown', closeOnEscape);
    return () => window.removeEventListener('keydown', closeOnEscape);
  }, [historyOpen]);

  const openHistory = async () => {
    setHistoryOpen(true);
    setHistory([]);
    setHistoryError('');
    setHistoryLoading(true);
    const isSfi = String(property.modalidade || '').toLowerCase().includes('sfi');
    const isOpenBid = String(property.modalidade || '').toLowerCase().includes('licitação aberta');
    setHistoryLoadingMessage(isSfi || isOpenBid ? 'Consultando as datas do leilão na Caixa. Se necessário, o Chrome abrirá para a verificação de segurança.' : 'Carregando histórico...');
    try {
      const result = await getPropertyHistory(property.id, { url: officialUrl, modality: property.modalidade });
      const records = Array.isArray(result.history) ? result.history : [];
      setHistory(records);
      const today = new Intl.DateTimeFormat('en-CA', { timeZone: 'America/Sao_Paulo' }).format(new Date());
      const upcomingDates = records
        .filter((record) => record.sale_date)
        .map((record) => ({
          date: String(record.sale_date).slice(0, 10),
          round: record.round || Number(String(record.modality || '').match(/(1|2)º Leilão/i)?.[1]) || null,
          time: record.sale_time || null,
        }))
        .filter((record) => record.date >= today)
        .sort((a, b) => a.date.localeCompare(b.date) || (a.round || 0) - (b.round || 0));
      setNextAuction(upcomingDates[0] || null);
      if (result.scrape_attempted && !result.scraped && records.length === 0) {
        setHistoryError('Não foi possível extrair as datas da página da Caixa. Confira se a verificação de segurança no Chrome foi concluída e tente novamente.');
      }
    } catch (error) {
      setHistoryError(error.message || 'Não foi possível carregar o histórico. Tente novamente.');
    } finally {
      setHistoryLoading(false);
    }
  };

  return (
    <article className="property-card">
      <div className="property-image" aria-label="Imagem do imóvel">
        {imageUrl && !imageFailed ? (
          <img src={imageUrl} alt={`Foto de ${property.tipo || 'imóvel'}`} onError={() => setImageFailed(true)} />
        ) : <><span className="property-image-icon">⌂</span><span>Imagem não disponível</span></>}
      </div>
      <div className="property-body">
        <h3 className="property-type">{property.tipo || 'Imóvel'}</h3>
        <p className="property-location">{property.cidade || 'Cidade não informada'} / {property.uf || '—'}</p>
        <p className="property-address">{property.endereco || 'Endereço não informado'}{property.bairro ? ` - ${property.bairro}` : ''}</p>
        <div className="property-info">
          <span className="property-price">{money(property.preco)}</span>
          <span><strong>Avaliação:</strong> {money(property.avaliacao)}</span>
          <span><strong>Área privativa:</strong> {property.areaPrivativa != null ? `${property.areaPrivativa} m²` : '—'}</span>
          <span><strong>Quartos:</strong> {property.quartos ?? '—'} &nbsp; <strong>Vagas:</strong> {property.vagas ?? '—'}</span>
          <span><strong>Modalidade:</strong> {property.modalidade || '—'} </span>
          <span>{nextAuction && <> <strong> Próximo leilão:</strong> {formatDate(nextAuction.date)}{nextAuction.round ? ` (${nextAuction.round}º)` : ''}{nextAuction.time ? `, ${nextAuction.time}` : ''}</>}</span>
        </div>
        <div className="property-badges">
          {property.desconto != null && <span className="badge badge-discount">{property.desconto}% de desconto</span>}
          {property.financiamento && <span className="badge">Financiável</span>}
        </div>
        <div className="property-actions">
          <div className="property-action-buttons">
            <button type="button" className="history-button" onClick={openHistory}>Histórico</button>
            <button type="button" className="analysis-button" onClick={() => setAnalysisOpen(true)}>Análise</button>
          </div>
          <a href={officialUrl} target="_blank" rel="noreferrer" className="detail-link">Ver detalhes oficiais</a>
        </div>
      </div>
      {historyOpen && createPortal(
        <div className="history-overlay" onMouseDown={(event) => { if (event.target === event.currentTarget) setHistoryOpen(false); }}>
          <section className="history-dialog" role="dialog" aria-modal="true" aria-labelledby={`history-title-${property.id}`}>
            <header className="history-header">
              <h2 id={`history-title-${property.id}`}>Histórico de leilões</h2>
              <button type="button" className="history-close" aria-label="Fechar histórico" onClick={() => setHistoryOpen(false)}>×</button>
            </header>
            {historyLoading && <p className="history-state" role="status">{historyLoadingMessage}</p>}
            {!historyLoading && historyError && <p className="history-state history-error" role="alert">{historyError}</p>}
            {!historyLoading && !historyError && history.length === 0 && <p className="history-state">Nenhum histórico de leilões encontrado.</p>}
            {!historyLoading && !historyError && history.length > 0 && (
              <div className="history-table-wrap">
                <table className="history-table">
                  <thead><tr><th>Modalidade</th><th>Data do leilão</th><th>Preço</th></tr></thead>
                  <tbody>{history.map((item, index) => (
                    <tr key={item.auction_event_id || `${item.sale_date}-${index}`}>
                      <td>{item.modality || '—'}</td><td>{formatDate(item.sale_date)}</td><td>{money(item.minimum_sale_value)}</td>
                    </tr>
                  ))}</tbody>
                </table>
              </div>
            )}
          </section>
        </div>, document.body,
      )}
      {analysisOpen && <MarketAnalysisDialog property={property} isBeloHorizonteSelected={isBeloHorizonteSelected} onClose={() => setAnalysisOpen(false)} />}
    </article>
  );
};

export default PropertyCard;
