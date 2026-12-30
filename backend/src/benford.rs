//! Análisis agregado del primer dígito significativo de montos de contratación.

use serde::{Deserialize, Serialize};

/// Con 110 montos, incluso el dígito menos frecuente (9) tiene una frecuencia
/// esperada de al menos cinco observaciones bajo la ley de Benford.
pub const MIN_BENFORD_SAMPLE: usize = 110;

/// Resumen sin los montos originales. El índice cero corresponde al dígito 1.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct BenfordAnalysis {
    /// Cantidad de montos finitos y estrictamente positivos.
    pub sample_size: usize,
    /// Cantidad de montos descartados.
    pub excluded: usize,
    /// Frecuencias absolutas observadas para los dígitos 1 a 9.
    pub observed: [usize; 9],
    /// Frecuencias absolutas esperadas para el tamaño de muestra válido.
    pub expected: [f64; 9],
    /// Estadístico de Pearson, ausente si la muestra es insuficiente.
    pub chi_square: Option<f64>,
    /// Probabilidad de cola superior con ocho grados de libertad.
    /// Una muestra insuficiente produce `None` y debe quedar sin calificar.
    pub p_value: Option<f64>,
}

/// Contrasta los primeros dígitos de montos positivos con la ley de Benford.
/// Excluye ceros, negativos, infinitos y NaN antes de aplicar el mínimo de muestra.
///
/// Use observaciones independientes que abarquen varios órdenes de magnitud.
/// Los precios fijados por tarifa o filtrados por umbrales pueden sesgar la prueba.
/// Una desviación sugiere revisar el conjunto, sin atribuir fraude a un contrato.
///
/// ```
/// use veeduria_risk::analyze_benford;
/// let resumen = analyze_benford(&[0.025, 350.0, 0.0]);
/// assert_eq!(resumen.sample_size, 2);
/// assert_eq!(resumen.p_value, None);
/// ```
pub fn analyze_benford(amounts: &[f64]) -> BenfordAnalysis {
    let mut observed = [0; 9];
    for &amount in amounts {
        if amount.is_finite() && amount > 0.0 {
            // La notación científica conserva el primer dígito decimal incluso
            // en valores subnormales y junto a potencias de diez.
            let decimal = format!("{amount:e}");
            observed[usize::from(decimal.as_bytes()[0] - b'1')] += 1;
        }
    }

    let sample_size = observed.iter().sum::<usize>();
    let expected = std::array::from_fn(|i| {
        let digit = (i + 1) as f64;
        sample_size as f64 * (1.0 + 1.0 / digit).log10()
    });
    let chi_square = (sample_size >= MIN_BENFORD_SAMPLE).then(|| {
        observed
            .iter()
            .zip(expected)
            .map(|(&count, mean)| (count as f64 - mean).powi(2) / mean)
            .sum::<f64>()
    });
    let p_value = chi_square.map(|statistic| {
        // Para 9 categorías sin parámetros ajustados, la cola de chi²(8)
        // se reduce a exp(-t) por la suma de t^k/k! para k de 0 a 3.
        let t = statistic / 2.0;
        ((-t).exp() * (1.0 + t * (1.0 + t * (0.5 + t / 6.0)))).min(1.0)
    });

    BenfordAnalysis {
        sample_size,
        excluded: amounts.len() - sample_size,
        observed,
        expected,
        chi_square,
        p_value,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sin_montos_validos() {
        for values in [
            &[][..],
            &[0.0, -1.0, f64::NAN, f64::INFINITY, f64::NEG_INFINITY],
        ] {
            let result = analyze_benford(values);
            assert_eq!(result.excluded, values.len());
            assert_eq!(result.expected, [0.0; 9]);
            assert_eq!(result.chi_square, None);
            assert_eq!(result.p_value, None);
        }
    }

    #[test]
    fn digitos_en_extremos_y_decimales() {
        let result = analyze_benford(&[
            f64::MAX,
            0.0025,
            300.0,
            f64::from_bits(1),
            9.999999999999998,
            10.0,
        ]);
        assert_eq!(result.observed, [2, 1, 1, 0, 1, 0, 0, 0, 1]);
    }

    #[test]
    fn umbral_despues_de_excluir() {
        let mut values = [9.0; MIN_BENFORD_SAMPLE];
        values[0] = -1.0;
        assert_eq!(analyze_benford(&values).p_value, None);
        values[0] = 9.0;
        let result = analyze_benford(&values);
        assert!(result.expected.iter().all(|&n| n >= 5.0));
        assert!(result.p_value.unwrap() < 0.01);
    }

    #[test]
    fn distribucion_uniforme_con_referencia_numerica() {
        let values: Vec<_> = (1..=9).cycle().take(180).map(f64::from).collect();
        let result = analyze_benford(&values);
        assert!((result.chi_square.unwrap() - 72.30569272419241).abs() < 1e-10);
        assert!((result.p_value.unwrap() - 1.7053091021657844e-12).abs() < 1e-22);
    }

    #[test]
    fn frecuencias_cercanas_a_benford() {
        let mut values = Vec::new();
        for (i, n) in [301, 176, 125, 97, 79, 67, 58, 51, 46]
            .into_iter()
            .enumerate()
        {
            values.extend(vec![(i + 1) as f64; n]);
        }
        assert!((0.99..=1.0).contains(&analyze_benford(&values).p_value.unwrap()));
    }
}
