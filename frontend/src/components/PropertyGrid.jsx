import React from 'react';
import PropertyCard from './PropertyCard';

const PropertyGrid = ({ properties = [] }) => {
  if (properties.length === 0) {
    return <p className="empty-message">Nenhum imóvel encontrado com esses filtros.</p>;
  }

  return (
    <div className="property-grid">
      {properties.map((property) => <PropertyCard key={property.id} property={property} />)}
    </div>
  );
};

export default PropertyGrid;
