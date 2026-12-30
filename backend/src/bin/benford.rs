use std::io::{self, Read};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut input = String::new();
    io::stdin().read_to_string(&mut input)?;
    let values = input.lines().map(str::parse::<f64>).collect::<Result<Vec<_>, _>>()?;
    println!("{}", serde_json::to_string(&veeduria_risk::analyze_benford(&values))?);
    Ok(())
}
