// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Leptron contributors

use asc_arsc::{Config, EntryValue, ResTable};
use std::fs::File;
use std::io::Read;
use zip::ZipArchive;

const TABLE_LIMIT: u64 = 24 * 1024 * 1024;
const TOTAL_LIMIT: u64 = 48 * 1024 * 1024;
const MAX_SPLITS: usize = 64;

pub struct Text {
    pub value: String,
    pub origin: String,
}

pub fn locale(value: Option<&str>) -> Result<Config, String> {
    let Some(value) = value else { return Ok(Config::any_device()) };
    let bad = || "Use a locale such as en, fr-CA or zh-Hant-TW.".to_string();
    let mut tags = value.split('-');
    let language = tags.next().ok_or_else(bad)?.to_ascii_lowercase();
    if !(2..=3).contains(&language.len()) || !language.bytes().all(|c| c.is_ascii_lowercase()) {
        return Err(bad());
    }
    let pack = |bytes: &[u8], base: u8| {
        if bytes.len() == 2 {
            [bytes[0], bytes[1]]
        } else {
            let [a, b, c] = [bytes[0] - base, bytes[1] - base, bytes[2] - base];
            [0x80 | (c << 2) | (b >> 3), (b << 5) | a]
        }
    };
    let mut config = Config { language: pack(language.as_bytes(), b'a'), ..Config::any_device() };
    for tag in tags {
        if tag.len() == 4 && tag.bytes().all(|c| c.is_ascii_alphabetic())
            && config.locale_script == [0; 4] && config.country == [0; 2]
        {
            config.locale_script.copy_from_slice(tag.to_ascii_lowercase().as_bytes());
            config.locale_script[0].make_ascii_uppercase();
        } else if config.country == [0; 2] && ((tag.len() == 2 && tag.bytes().all(|c| c.is_ascii_alphabetic()))
            || (tag.len() == 3 && tag.bytes().all(|c| c.is_ascii_digit())))
        {
            config.country = pack(tag.to_ascii_uppercase().as_bytes(), b'0');
        } else {
            return Err(bad());
        }
    }
    Ok(config)
}

pub struct Resources {
    tables: Vec<(String, ResTable)>,
    pub incomplete: bool,
}

impl Resources {
    pub fn read(apk: &str, splits: impl Iterator<Item = String>) -> Self {
        let mut result = Self { tables: Vec::new(), incomplete: false };
        let mut remaining = TOTAL_LIMIT;
        if !apk.ends_with(".xml") {
            result.read_base(apk, &mut remaining);
        }
        for (index, path) in splits.enumerate() {
            if index == MAX_SPLITS {
                result.incomplete = true;
                break;
            }
            match File::open(path) {
                Ok(file) => result.push(file, format!("split:{}", index + 1), &mut remaining),
                Err(_) => result.incomplete = true,
            }
        }
        result
    }

    fn read_base(&mut self, path: &str, remaining: &mut u64) {
        let Ok(file) = File::open(path) else { self.incomplete = true; return };
        let Ok(mut zip) = ZipArchive::new(file) else { self.incomplete = true; return };
        match zip.by_name("resources.arsc") {
            Ok(entry) => self.push(entry, "base".into(), remaining),
            Err(zip::result::ZipError::FileNotFound) => {}
            Err(_) => self.incomplete = true,
        };
    }

    fn push(&mut self, input: impl Read, origin: String, remaining: &mut u64) {
        let cap = TABLE_LIMIT.min(*remaining);
        let mut bytes = Vec::new();
        if cap == 0 || input.take(cap + 1).read_to_end(&mut bytes).is_err() || bytes.len() as u64 > cap {
            // Charge oversized or unreadable input too, so additional files
            // cannot repeatedly consume the aggregate work budget.
            *remaining -= cap.min(bytes.len() as u64);
            self.incomplete = true;
            return;
        }
        *remaining -= bytes.len() as u64;
        match ResTable::parse(bytes) {
            Ok(table) => {
                self.incomplete |= !table.warnings().is_empty();
                self.tables.push((origin, table));
            }
            Err(_) => self.incomplete = true,
        }
    }

    pub fn text(&self, attribute: Option<&String>, requested: &Config) -> Option<Text> {
        let value = attribute?;
        if let Some(reference) = value.strip_prefix("ResourceValueType::Reference/") {
            let id = reference.parse().ok()?;
            // Try the requested locale and its compatible defaults first.
            // English is the only language fallback for a table without an
            // applicable default. Never choose an arbitrary translation.
            let english = Config { language: *b"en", ..Config::any_device() };
            self.resolve(id, requested).or_else(|| self.resolve(id, &english))
        } else {
            display(super::literal(Some(value))?).map(|value| Text { value, origin: "literal".into() })
        }
    }

    fn resolve(&self, mut id: u32, requested: &Config) -> Option<Text> {
        let mut seen = Vec::new();
        for _ in 0..16 {
            if seen.contains(&id) || id >> 24 == 1 {
                return None;
            }
            seen.push(id);
            let mut best: Option<(asc_arsc::ConfigValue, &ResTable, &str)> = None;
            for (origin, table) in &self.tables {
                if let Some(entry) = table.best_value(id, requested) {
                    if best.as_ref().is_none_or(|(previous, _, _)|
                        entry.config.is_better_than(&previous.config, requested)) {
                        best = Some((entry, table, origin));
                    }
                }
            }
            let (entry, table, origin) = best?;
            match entry.value {
                EntryValue::Simple(value) if value.kind == 1 && value.data != 0 => id = value.data,
                EntryValue::Simple(value) if value.kind == 3 => {
                    let text = table.string(value.data)?;
                    return display(&text).map(|value| Text { value, origin: origin.into() });
                }
                _ => return None,
            }
        }
        None
    }
}

fn display(value: &str) -> Option<String> {
    let chars: String = value.trim().chars().filter(|c| !c.is_control() && !dangerous_format(*c))
        .take(512).collect();
    let trimmed = chars.trim();
    trimmed.chars().any(|c|
        !c.is_whitespace() && !matches!(c, '\u{00ad}' | '\u{200b}'..='\u{200f}' | '\u{2060}' | '\u{feff}'))
        .then(|| trimmed.into())
}

fn dangerous_format(c: char) -> bool {
    matches!(c, '\u{202a}'..='\u{202e}' | '\u{2066}'..='\u{2069}')
}
