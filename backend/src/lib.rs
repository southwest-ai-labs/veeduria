pub mod benford;

pub use benford::{analyze_benford, BenfordAnalysis, MIN_BENFORD_SAMPLE};

use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub enum RiskSeverity {
    Low,
    Medium,
    High,
    Critical,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub enum RiskDimension {
    BenfordAnomaly,
    BidderConcentration,
    PriceDeviation,
    SIGEPConflict,
    UrgencyOveruse,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RiskSignal {
    pub dimension: RiskDimension,
    pub score: f64,
    pub weight: f64,
    pub severity: RiskSeverity,
    pub detail: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ContractRiskAssessment {
    pub contract_id: String,
    pub composite_risk_score: f64,
    pub severity: RiskSeverity,
    pub signals: Vec<RiskSignal>,
    pub explanation: String,
}

pub struct MLRiskMatrix;

impl MLRiskMatrix {
    pub fn assess_contract(
        contract_id: &str,
        benford_p_value: f64,
        num_bidders: usize,
        price_ratio_vs_historical_mean: f64,
        has_sigep_inhabilitado: bool,
        is_urgencia_manifiesta: bool,
    ) -> ContractRiskAssessment {
        let mut signals = Vec::new();
        let mut total_score = 0.0;
        let mut total_weight = 0.0;

        // 1. Benford Anomaly (weight 25)
        let (benford_score, benford_sev, benford_detail) = if benford_p_value < 0.01 {
            (
                1.0,
                RiskSeverity::Critical,
                "Fuerte desviación en distribución de dígitos (p < 0.01)".to_string(),
            )
        } else if benford_p_value < 0.05 {
            (
                0.6,
                RiskSeverity::Medium,
                "Anomalía leve en distribución de dígitos (p < 0.05)".to_string(),
            )
        } else {
            (
                0.0,
                RiskSeverity::Low,
                "Distribución de dígitos conforme a Ley de Benford".to_string(),
            )
        };
        signals.push(RiskSignal {
            dimension: RiskDimension::BenfordAnomaly,
            score: benford_score,
            weight: 25.0,
            severity: benford_sev,
            detail: benford_detail,
        });
        total_score += benford_score * 25.0;
        total_weight += 25.0;

        // 2. Bidder Concentration (weight 25)
        let (bid_score, bid_sev, bid_detail) = match num_bidders {
            0 | 1 => (
                1.0,
                RiskSeverity::High,
                "Proponente único / sin concurrencia".to_string(),
            ),
            2 => (
                0.5,
                RiskSeverity::Medium,
                "Baja concurrencia (solo 2 proponentes)".to_string(),
            ),
            _ => (
                0.0,
                RiskSeverity::Low,
                "Concurrencia plural adecuada".to_string(),
            ),
        };
        signals.push(RiskSignal {
            dimension: RiskDimension::BidderConcentration,
            score: bid_score,
            weight: 25.0,
            severity: bid_sev,
            detail: bid_detail,
        });
        total_score += bid_score * 25.0;
        total_weight += 25.0;

        // 3. Price Deviation (weight 20)
        let (price_score, price_sev, price_detail) = if price_ratio_vs_historical_mean > 1.4 {
            (
                1.0,
                RiskSeverity::High,
                "Sobrecosto estimado superior al 40% sobre promedio histórico".to_string(),
            )
        } else if price_ratio_vs_historical_mean > 1.2 {
            (
                0.5,
                RiskSeverity::Medium,
                "Variación de precio 20%-40% sobre promedio".to_string(),
            )
        } else {
            (
                0.0,
                RiskSeverity::Low,
                "Precio alineado con referencias históricas".to_string(),
            )
        };
        signals.push(RiskSignal {
            dimension: RiskDimension::PriceDeviation,
            score: price_score,
            weight: 20.0,
            severity: price_sev,
            detail: price_detail,
        });
        total_score += price_score * 20.0;
        total_weight += 20.0;

        // 4. SIGEP Inhabilitados (weight 20)
        let (sigep_score, sigep_sev, sigep_detail) = if has_sigep_inhabilitado {
            (
                1.0,
                RiskSeverity::Critical,
                "Contratista reportado con sanciones activas en SIGEP".to_string(),
            )
        } else {
            (
                0.0,
                RiskSeverity::Low,
                "Sin antecedentes de inhabilidad en SIGEP".to_string(),
            )
        };
        signals.push(RiskSignal {
            dimension: RiskDimension::SIGEPConflict,
            score: sigep_score,
            weight: 20.0,
            severity: sigep_sev,
            detail: sigep_detail,
        });
        total_score += sigep_score * 20.0;
        total_weight += 20.0;

        // 5. Urgencia Manifiesta (weight 10)
        let (urg_score, urg_sev, urg_detail) = if is_urgencia_manifiesta {
            (
                0.8,
                RiskSeverity::Medium,
                "Contratación directa por causal de urgencia manifiesta".to_string(),
            )
        } else {
            (0.0, RiskSeverity::Low, "Modalidad ordinaria".to_string())
        };
        signals.push(RiskSignal {
            dimension: RiskDimension::UrgencyOveruse,
            score: urg_score,
            weight: 10.0,
            severity: urg_sev,
            detail: urg_detail,
        });
        total_score += urg_score * 10.0;
        total_weight += 10.0;

        let composite_score = ((total_score / total_weight) * 100.0).round();
        let severity = if composite_score >= 75.0 || has_sigep_inhabilitado {
            RiskSeverity::Critical
        } else if composite_score >= 50.0 {
            RiskSeverity::High
        } else if composite_score >= 20.0 {
            RiskSeverity::Medium
        } else {
            RiskSeverity::Low
        };

        let explanation = format!(
            "Evaluación de riesgo compuesto: {}/100 (Nivel {:?}) basada en 5 dimensiones de auditoría.",
            composite_score, severity
        );

        ContractRiskAssessment {
            contract_id: contract_id.to_string(),
            composite_risk_score: composite_score,
            severity,
            signals,
            explanation,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_assess_clean_contract() {
        let assessment = MLRiskMatrix::assess_contract(
            "CO1.OK.100",
            0.45,  // normal Benford
            5,     // 5 bidders
            1.05,  // normal price
            false, // no sanctions
            false, // regular modality
        );

        assert_eq!(assessment.composite_risk_score, 0.0);
        assert_eq!(assessment.severity, RiskSeverity::Low);
        assert_eq!(assessment.signals.len(), 5);
    }

    #[test]
    fn test_assess_critical_contract() {
        let assessment = MLRiskMatrix::assess_contract(
            "CO1.CRIT.200",
            0.001, // anomalous Benford
            1,     // single bidder
            1.60,  // 60% over historical
            true,  // SIGEP sanction
            true,  // urgencia manifiesta
        );

        assert!(assessment.composite_risk_score >= 80.0);
        assert_eq!(assessment.severity, RiskSeverity::Critical);
    }

    #[test]
    fn test_assess_medium_risk() {
        let assessment = MLRiskMatrix::assess_contract(
            "CO1.MED.300",
            0.20,
            2,    // 2 bidders
            1.25, // 25% overcost
            false,
            false,
        );

        assert!(assessment.composite_risk_score >= 20.0 && assessment.composite_risk_score < 50.0);
        assert_eq!(assessment.severity, RiskSeverity::Medium);
    }
}
