/* Field labels, advisory choices, and local metadata validation for the capture panel. */
(() => {
  const TEXT_FIELDS = Object.freeze([
    "entry_type", "source_kind", "title", "subtitle", "journal", "journal_abbrev",
    "volume", "issue", "pages", "page_start", "page_end", "article_number",
    "publication_date", "booktitle", "publisher", "publisher_place", "edition",
    "series", "chapter", "url", "website", "site_name", "access_date", "abstract",
    "language", "note", "raw_entry", "doi", "pmid", "pmcid", "arxiv_id", "isbn", "issn",
    "container_title",
  ]);
  const PERSON_FIELDS = Object.freeze(["name", "given", "family", "particle", "suffix", "literal", "orcid"]);
  const FIELD_LABELS = Object.freeze({
    entry_type: "Document type",
    source_kind: "Source category",
    title: "Title",
    subtitle: "Subtitle",
    journal: "Journal",
    journal_abbrev: "Journal abbreviation",
    volume: "Volume",
    issue: "Issue",
    pages: "Pages",
    page_start: "First page",
    page_end: "Last page",
    article_number: "Article number",
    publication_date: "Publication date",
    booktitle: "Book or proceedings title",
    publisher: "Publisher",
    publisher_place: "Publisher location",
    edition: "Edition",
    series: "Series",
    chapter: "Chapter",
    url: "URL",
    website: "Website",
    site_name: "Site name",
    access_date: "Last access",
    abstract: "Abstract",
    language: "Language",
    note: "Note",
    raw_entry: "Original bibliography entry",
    doi: "DOI",
    pmid: "PMID",
    pmcid: "PMCID",
    arxiv_id: "arXiv ID",
    isbn: "ISBN",
    issn: "ISSN",
    container_title: "Container title",
    year: "Year",
  });
  const PERSON_LABELS = Object.freeze({
    name: "Name",
    given: "Given name",
    family: "Family name",
    particle: "Name particle",
    suffix: "Suffix",
    literal: "Literal name",
    orcid: "ORCID",
  });
  const CHOICES = Object.freeze({
    entry_type: Object.freeze([
      ["article", "Journal article"],
      ["book", "Book"],
      ["incollection", "Book chapter"],
      ["inproceedings", "Conference paper"],
      ["report", "Report"],
      ["thesis", "Thesis"],
      ["online", "Web page"],
      ["misc", "Other publication"],
    ]),
    source_kind: Object.freeze([
      ["article_like", "Article-like"],
      ["book_like", "Book-like"],
      ["chapter_like", "Chapter-like"],
      ["report_like", "Report-like"],
      ["webpage_like", "Web page-like"],
      ["unknown", "Unknown"],
      ["legal_instrument", "Legal instrument"],
    ]),
    language: Object.freeze([
      ["en", "English (en)"],
      ["it", "Italian (it)"],
      ["fr", "French (fr)"],
      ["de", "German (de)"],
      ["es", "Spanish (es)"],
      ["pt", "Portuguese (pt)"],
      ["nl", "Dutch (nl)"],
      ["zh", "Chinese (zh)"],
      ["ja", "Japanese (ja)"],
      ["ko", "Korean (ko)"],
      ["ru", "Russian (ru)"],
      ["ar", "Arabic (ar)"],
    ]),
  });
  const SELECT_FIELDS = Object.freeze(Object.keys(CHOICES));
  const OTHER_VALUE = "__callimachus_other__";
  const SENSITIVE_QUERY_KEYS = new Set([
    "access_token", "api_key", "apikey", "auth", "authorization", "key", "password",
    "session", "signature", "sig", "token",
  ]);
  const CONTROL_CHARS = /[\u0000-\u0008\u000b\u000c\u000e-\u001f]/u;

  function codePointLength(value) {
    return Array.from(value).length;
  }

  function fieldError(message, field) {
    const error = new Error(message);
    error.field = field;
    return error;
  }

  function cleanText(value, label, field, limit = null) {
    if (typeof value !== "string") {
      throw fieldError(label + " must be text.", field);
    }
    if (CONTROL_CHARS.test(value)) {
      throw fieldError(label + " contains a control character.", field);
    }
    const cleaned = value.trim();
    if (limit !== null && codePointLength(cleaned) > limit) {
      throw fieldError(label + " must be no longer than " + limit + " characters.", field);
    }
    return cleaned;
  }

  function paramsFromQuery(query) {
    const parser = new URL("https://metadata.invalid/?" + query);
    return [...parser.searchParams.entries()];
  }

  function encodeQuery(entries) {
    const parser = new URL("https://metadata.invalid/");
    for (const [key, value] of entries) parser.searchParams.append(key, value);
    return parser.search.slice(1);
  }

  function redactFragment(fragment) {
    const question = fragment.indexOf("?");
    const prefix = question < 0 ? "" : fragment.slice(0, question) + "?";
    const query = question < 0 ? fragment : fragment.slice(question + 1);
    if (!query.includes("=")) return fragment;
    const entries = paramsFromQuery(query);
    if (!entries.some(([key]) => SENSITIVE_QUERY_KEYS.has(key.toLowerCase()))) return fragment;
    return prefix + encodeQuery(entries.map(([key, value]) => [
      key,
      SENSITIVE_QUERY_KEYS.has(key.toLowerCase()) ? "[redacted]" : value,
    ]));
  }

  function sanitizeUrl(value, field = "url") {
    const cleaned = cleanText(value, FIELD_LABELS[field] || "URL", field, 8192);
    if (!cleaned) return "";
    let parsed;
    try {
      parsed = new URL(cleaned);
    } catch {
      throw fieldError("URL must be an HTTP or HTTPS address.", field);
    }
    const authority = parsed.href.match(/^[a-z]+:\/\/([^/?#]*)/iu)?.[1] || "";
    if (!["http:", "https:"].includes(parsed.protocol.toLowerCase()) ||
        !parsed.hostname || authority.includes("@")) {
      throw fieldError("URL must be an HTTP or HTTPS address without a username or password.", field);
    }
    const rawFragmentAt = cleaned.indexOf("#");
    const fragment = rawFragmentAt < 0 ? "" : cleaned.slice(rawFragmentAt + 1);
    const entries = [...parsed.searchParams.entries()].map(([key, item]) => [
      key,
      SENSITIVE_QUERY_KEYS.has(key.toLowerCase()) ? "[redacted]" : item,
    ]);
    parsed.search = "";
    for (const [key, item] of entries) parsed.searchParams.append(key, item);
    parsed.hash = "";
    const base = parsed.toString();
    return fragment ? base + "#" + redactFragment(fragment) : base;
  }

  function optionExists(field, value) {
    return CHOICES[field]?.some(([choice]) => choice === value) || false;
  }

  function updateOtherVisibility(select, customInput) {
    customInput.classList.toggle("hidden", select.value !== OTHER_VALUE);
    customInput.disabled = select.value !== OTHER_VALUE;
  }

  function appendOption(document, select, value, label) {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = label;
    select.append(option);
  }

  function createControl(document, field) {
    if (!CHOICES[field]) {
      const control = ["title", "abstract", "note", "raw_entry"].includes(field)
        ? document.createElement("textarea")
        : document.createElement("input");
      control.dataset.metadata = field;
      control.setAttribute("aria-label", FIELD_LABELS[field] || field);
      if (["title", "abstract", "note", "raw_entry"].includes(field)) {
        control.rows = field === "abstract" ? 3 : 2;
      }
      if (field === "year") {
        control.type = "number";
        control.min = "1";
        control.max = "9999";
        control.step = "1";
        control.inputMode = "numeric";
      }
      return { control, customInput: null };
    }

    const select = document.createElement("select");
    select.dataset.metadata = field;
    select.setAttribute("aria-label", FIELD_LABELS[field]);
    appendOption(document, select, "", "Not specified");
    for (const [value, label] of CHOICES[field]) appendOption(document, select, value, label);
    appendOption(document, select, OTHER_VALUE, "Other");
    const customInput = document.createElement("input");
    customInput.dataset.metadataOther = field;
    customInput.className = "custom-metadata-input hidden";
    customInput.setAttribute("aria-label", "Other " + FIELD_LABELS[field]);
    customInput.placeholder = "Enter " + FIELD_LABELS[field].toLowerCase();
    customInput.autocomplete = "off";
    select.addEventListener("change", () => updateOtherVisibility(select, customInput));
    updateOtherVisibility(select, customInput);
    return { control: select, customInput };
  }

  function readValue(document, field) {
    const control = document.querySelector('[data-metadata="' + field + '"]');
    if (!control) return "";
    if (CHOICES[field] && control.value === OTHER_VALUE) {
      return document.querySelector('[data-metadata-other="' + field + '"]')?.value || "";
    }
    return control.value;
  }

  function editorState(document) {
    const state = {};
    for (const field of SELECT_FIELDS) {
      const select = document.querySelector('[data-metadata="' + field + '"]');
      const customInput = document.querySelector('[data-metadata-other="' + field + '"]');
      if (select && customInput) {
        state[field] = { selected: select.value, custom: customInput.value };
      }
    }
    return state;
  }

  function setValue(document, field, value, state = null) {
    const control = document.querySelector('[data-metadata="' + field + '"]');
    if (!control) return;
    const raw = value === null || value === undefined ? "" : String(value);
    if (!CHOICES[field]) {
      control.value = raw;
      return;
    }
    const customInput = document.querySelector('[data-metadata-other="' + field + '"]');
    const stateSelected = state?.selected;
    const stateCustom = state?.custom === undefined ? "" : String(state.custom);
    const stateValue = stateSelected === OTHER_VALUE ? stateCustom : stateSelected || "";
    const explicitBlankOther = stateSelected === OTHER_VALUE && !stateCustom.trim() && !raw;
    if (state && (stateValue === raw || explicitBlankOther)) {
      control.value = stateSelected;
      customInput.value = stateCustom;
      updateOtherVisibility(control, customInput);
      return;
    }
    if (!raw) {
      control.value = "";
      customInput.value = stateCustom;
    } else if (optionExists(field, raw)) {
      control.value = raw;
      customInput.value = stateCustom;
    } else {
      control.value = OTHER_VALUE;
      customInput.value = raw;
    }
    updateOtherVisibility(control, customInput);
  }

  function sanitizePeople(value, label, field) {
    if (value === null || value === undefined) return [];
    if (typeof value === "string") {
      return cleanText(value, label, field);
    }
    if (!Array.isArray(value)) throw fieldError(label + " must be text or a list of people.", field);
    return value.map((person, index) => {
      if (typeof person === "string") {
        return cleanText(person, label + " " + (index + 1), field);
      }
      if (!person || typeof person !== "object" || Array.isArray(person)) {
        throw fieldError(label + " " + (index + 1) + " must be a person record.", field);
      }
      const cleanPerson = {};
      for (const key of PERSON_FIELDS) {
        if (person[key] === undefined || person[key] === null || person[key] === "") continue;
        cleanPerson[key] = cleanText(
          person[key],
          label + " " + (index + 1) + " " + PERSON_LABELS[key].toLowerCase(),
          field,
        );
      }
      for (const key of Object.keys(person)) {
        if (!PERSON_FIELDS.includes(key)) {
          throw fieldError(label + " " + (index + 1) + " has an unsupported field.", field);
        }
      }
      return cleanPerson;
    });
  }

  function sanitizeMetadata(metadata, fallbackSourceUrl = "", yearBadInput = false, editorState = null) {
    if (!metadata || typeof metadata !== "object" || Array.isArray(metadata)) {
      throw new Error("Bibliographic metadata must be an object.");
    }
    if (yearBadInput) throw fieldError("Year must be a whole number from 1 to 9999.", "year");
    const result = {};
    for (const field of TEXT_FIELDS) {
      const value = metadata[field];
      if (value === null || value === undefined || value === "") continue;
      const limit = field === "source_kind" ? 80 : field === "edition" ? 200 : null;
      const cleaned = field === "url"
        ? sanitizeUrl(value, field)
        : cleanText(value, FIELD_LABELS[field] || field, field, limit);
      if (!cleaned) continue;
      result[field] = cleaned;
    }

    const yearValue = metadata.year;
    if (yearValue !== null && yearValue !== undefined && yearValue !== "") {
      const yearText = typeof yearValue === "number"
        ? (Number.isInteger(yearValue) ? String(yearValue) : "")
        : cleanText(yearValue, FIELD_LABELS.year, "year");
      if (!/^\d{1,4}$/u.test(yearText)) {
        throw fieldError("Year must be a whole number from 1 to 9999.", "year");
      }
      const year = Number(yearText);
      if (!Number.isInteger(year) || year < 1 || year > 9999) {
        throw fieldError("Year must be a whole number from 1 to 9999.", "year");
      }
      result.year = year;
    }

    result.authors = sanitizePeople(metadata.authors, "Authors", "authors");
    result.editors = sanitizePeople(metadata.editors, "Editors", "editors");
    if (!result.url && typeof fallbackSourceUrl === "string" && /^https?:\/\//iu.test(fallbackSourceUrl.trim())) {
      result.url = sanitizeUrl(fallbackSourceUrl, "url");
    }
    for (const field of SELECT_FIELDS) {
      const state = editorState?.[field];
      if (state?.selected === OTHER_VALUE && !String(state.custom || "").trim()) {
        throw fieldError("Enter a custom value for " + FIELD_LABELS[field] + ".", field);
      }
    }
    return result;
  }

  function cleanReason(value, label, field) {
    const cleaned = cleanText(value, label, field, 1000);
    if (!cleaned) throw fieldError(label + " must not be empty.", field);
    return cleaned;
  }

  window.CallimachusMetadata = Object.freeze({
    TEXT_FIELDS,
    PERSON_FIELDS,
    FIELD_LABELS,
    PERSON_LABELS,
    CHOICES,
    SELECT_FIELDS,
    OTHER_VALUE,
    createControl,
    readValue,
    editorState,
    setValue,
    sanitizeMetadata,
    cleanReason,
  });
})();
