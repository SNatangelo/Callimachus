/* Bibliographic metadata of the page. The collector runs inside the page, so it is self-contained. */
function collectBibliographicMetadata() {
  // Chrome serializes this function for executeScript: every helper stays inside it, below the return.
  const page = new URL(location.href);
  const tags = readMetaTags();
  const googleBooks = Boolean(googleBookId(page));
  const amazonProduct = Boolean(amazonProductId(page));

  const coins = findCoinsRecord(recordAddresses());
  const articleUrl = coins && addCoinsTags(coins.record) ? coins.url : "";
  const declaredPdfUrls = readDeclaredPdfUrls();

  const nodes = readStructuredNodes();
  const nodesById = new Map(nodes.filter(node => typeof node["@id"] === "string").map(node => [node["@id"], node]));
  const explicitDoi = [first("citation_doi"), first("prism.doi"), first("dc.identifier.doi"),
    ...list(tags.get("dc.identifier"))]
    .map(doiFrom).find(Boolean);
  const article = findArticle(nodes, explicitDoi);
  const pageRows = readBookRows();
  const explicitIsbn = readExplicitIsbn(pageRows);
  const book = findBook(nodes, explicitIsbn);
  const isBook = Boolean(book || (!article && describesBook(explicitIsbn)));
  const work = isBook ? book : article;
  const bookRows = isBook ? pageRows : new Map();
  const contributors = isBook && amazonProduct ? readAmazonContributors() : { authors: [], editors: [] };
  const publication = publicationOf(work, nodesById);

  const metadata = firstUsableValues({
    ...titleFields(work, publication, bookRows, isBook),
    ...positionFields(article, publication),
    ...identifierFields(work, book, explicitDoi, explicitIsbn),
    ...publishingFields(work, book, nodesById, bookRows, isBook),
  });
  metadata.title ||= clean(pageTitle());
  const names = authorNames(work, nodesById, bookRows, contributors.authors);
  if (names?.length) metadata.authors = names.map(name => ({ name }));
  if (contributors.editors.length) metadata.editors = contributors.editors.map(name => ({ name }));
  const year = (first("citation_year") || metadata.publication_date || "").match(/\b\d{4}\b/u)?.[0];
  if (year && Number(year)) metadata.year = Number(year);
  if (metadata.page_start && !metadata.pages) {
    metadata.pages = metadata.page_end && metadata.page_end !== metadata.page_start
      ? `${metadata.page_start}–${metadata.page_end}` : metadata.page_start;
  }
  Object.assign(metadata, entryKind(isBook, Boolean(article || metadata.journal)));
  return { documentUrl: location.href, articleUrl, metadata, declaredPdfUrls: [...new Set(declaredPdfUrls)].slice(0, 8) };

  /* Values */

  function clean(value) {
    return String(value || "").replace(/[\u0000-\u001f\u007f]/gu, " ").trim().slice(0, 500);
  }

  function list(value) {
    return Array.isArray(value) ? value : value == null ? [] : [value];
  }

  function httpUrl(value) {
    if (!value) return "";
    try {
      const url = new URL(value, page);
      if (!/^https?:$/u.test(url.protocol) || url.username || url.password) return "";
      url.hash = "";
      return url.href;
    } catch { return ""; }
  }

  function doiFrom(value) {
    const doi = clean(value).replace(/^(?:doi:\s*|https?:\/\/(?:dx\.)?doi\.org\/)/iu, "");
    return /^10\.\d{4,9}\/[^\s<>]+$/u.test(doi) ? doi : "";
  }

  function isbnFrom(values) {
    const tokens = values.flatMap(value => clean(value).match(/[\d][\d\s\-]*[\dX]/giu) || [])
      .map(value => value.replace(/[\s\-]/gu, "").toUpperCase());
    const valid = tokens.filter(number => {
      const isbn13 = /^97[89]\d{10}$/u.test(number);
      if (!isbn13 && !/^\d{9}[\dX]$/u.test(number)) return false;
      const sum = [...number].reduce((total, digit, index) =>
        total + (digit === "X" ? 10 : Number(digit)) * (isbn13 ? (index % 2 ? 3 : 1) : 10 - index), 0);
      return sum % (isbn13 ? 10 : 11) === 0;
    });
    return valid.find(number => number.length === 13) || valid[0];
  }

  /* Addresses that identify one document */

  function googleBookId(url) {
    return /^(?:books|www)\.google\.(?:com|[a-z]{2}|(?:com|co)\.[a-z]{2})$/u.test(url.hostname)
      && /^\/books(?:\/|$)/u.test(url.pathname) && url.searchParams.get("id");
  }

  function amazonProductId(url) {
    return /^(?:www\.)?amazon\.(?:com|it|de|fr|es|co\.uk|co\.jp|com\.au|ca|in|com\.br|com\.mx|nl|pl|se|sg|sa|ae|eg|com\.be|ie|com\.tr)$/u.test(url.hostname)
      && url.pathname.match(/\/(?:dp|gp\/product)\/([a-z0-9]{10})(?:\/|$)/iu)?.[1]?.toUpperCase();
  }

  function documentKey(value) {
    if (typeof value !== "string" || !value.trim()) return "";
    try {
      const url = new URL(value, location.href);
      if (!/^https?:$/u.test(url.protocol)) return "";
      const volume = googleBookId(url);
      if (volume) return url.origin + "/books?id=" + encodeURIComponent(volume);
      const product = amazonProductId(url);
      if (product) return url.origin + "/dp/" + product;
      return url.origin + url.pathname.replace(/\/$/u, "");
    } catch { return ""; }
  }

  /* Meta tags and title */

  // An image or a form named "title" takes the place of document.title.
  function pageTitle() {
    return typeof document.title === "string" ? document.title : document.querySelector("title")?.textContent || "";
  }

  function readMetaTags() {
    const found = new Map();
    for (const node of document.head?.querySelectorAll("meta[content]") || []) {
      const name = clean(node.getAttribute("name") || node.getAttribute("property")).toLowerCase();
      const value = clean(node.getAttribute("content"));
      if (!name || !value) continue;
      const values = found.get(name) || [];
      if (values.length < 80 && !values.includes(value)) values.push(value);
      found.set(name, values);
    }
    return found;
  }

  function first(...keys) {
    return keys.map(key => tags.get(key)?.[0]).find(Boolean);
  }

  function readDeclaredPdfUrls() {
    return [
      ...list(tags.get("citation_pdf_url")),
      ...Array.from(document.querySelectorAll("link[rel~='alternate'][type='application/pdf'][href]"), link => link.getAttribute("href")),
    ].map(httpUrl).filter(Boolean);
  }

  /* COinS record of the article: it completes the meta tags, never replaces them */

  function showsPdf() {
    const viewerElements = document.querySelectorAll("iframe[src], embed[src], object[data]");
    return /^application\/pdf(?:[;\s]|$)/iu.test(document.contentType || "")
      || Array.from(viewerElements).some(element => {
        if (/^application\/pdf(?:[;\s]|$)/iu.test(element.getAttribute("type") || "")) return true;
        const link = httpUrl(element.getAttribute("src"));
        if (!link) return false;
        const viewer = new URL(link);
        return /\/viewer\.html$/iu.test(viewer.pathname) && viewer.searchParams.has("file");
      })
      || !!document.querySelector?.("#viewer .page, .pdfViewer .page");
  }

  // The page itself and, when it only shows the PDF, the article page it links to.
  function recordAddresses() {
    const addresses = new Set([httpUrl(location.href)]);
    if (!showsPdf()) return addresses;
    const sameSiteLinks = selector => [...new Set(Array.from(document.querySelectorAll(selector), link =>
      httpUrl(link.getAttribute("href"))).filter(url => url && new URL(url).origin === page.origin))];
    for (const url of sameSiteLinks("a[rel~='up'][href], link[rel~='up'][href], link[rel~='canonical'][href]")) addresses.add(url);
    const headerLinks = sameSiteLinks("header a[href]:not([download])");
    if (headerLinks.length === 1) addresses.add(headerLinks[0]);
    return addresses;
  }

  function findCoinsRecord(addresses) {
    const records = new Map();
    for (const node of document.querySelectorAll(".Z3988[title]")) {
      const data = node.getAttribute("title") || "";
      if (!data || data.length > 16_000) continue;
      const record = new URLSearchParams(data);
      if (record.get("rft_val_fmt") !== "info:ofi/fmt:kev:mtx:journal" || !clean(record.get("rft.atitle"))) continue;
      const urls = record.getAll("rft_id").filter(value => /^https?:\/\//iu.test(value)).map(httpUrl);
      const url = urls.find(value => value && addresses.has(value));
      if (url) records.set(data, { record, url });
    }
    return records.size === 1 ? [...records.values()][0] : undefined;
  }

  // Returns false, and adds nothing, when the record names another DOI than the page.
  function addCoinsTags(record) {
    const doi = record.getAll("rft_id").map(value => doiFrom(value.replace(/^info:doi\//iu, ""))).find(Boolean);
    const pageDoi = doiFrom(first("citation_doi", "prism.doi", "dc.identifier.doi"));
    if (pageDoi && doi && pageDoi.toLowerCase() !== doi.toLowerCase()) return false;
    const fields = {
      citation_title: record.get("rft.atitle"),
      citation_journal_title: record.get("rft.jtitle") || record.get("rft.title"),
      citation_volume: record.get("rft.volume"),
      citation_issue: record.get("rft.issue"),
      citation_firstpage: record.get("rft.spage"),
      citation_lastpage: record.get("rft.epage"),
      citation_pages: record.get("rft.pages"),
      citation_article_number: record.get("rft.artnum"),
      citation_issn: record.get("rft.issn") || record.get("rft.eissn"),
      citation_date: record.get("rft.date"),
      citation_doi: doi,
    };
    for (const [name, value] of Object.entries(fields)) {
      const normalized = clean(value);
      if (normalized && !tags.has(name)) tags.set(name, [normalized]);
    }
    const authors = record.getAll("rft.au").map(clean).filter(Boolean).slice(0, 80);
    const surname = clean(record.get("rft.aulast"));
    if (surname) authors[0] = [clean(record.get("rft.aufirst")), surname].filter(Boolean).join(" ");
    if (authors.length && !["citation_author", "dc.creator", "dcterms.creator"].some(name => tags.has(name))) {
      tags.set("citation_author", authors);
    }
    return true;
  }

  /* Structured data (JSON-LD) */

  function readStructuredNodes() {
    const found = [];
    const addNodes = (value, depth = 0) => {
      if (depth > 4) return;
      for (const item of list(value)) {
        if (found.length >= 128) return;
        if (!item || typeof item !== "object" || Array.isArray(item)) continue;
        found.push(item);
        addNodes(item["@graph"], depth + 1);
        addNodes(item.mainEntity, depth + 1);
      }
    };
    for (const script of document.querySelectorAll?.('script[type="application/ld+json"]') || []) {
      const data = script.textContent || "";
      if (data.length > 256_000) continue;
      try { addNodes(JSON.parse(data)); } catch { /* Continue with other publisher metadata. */ }
    }
    return found;
  }

  function hasType(node, name) {
    return list(node?.["@type"]).some(type =>
      typeof type === "string" && type.split(/[/:#]/u).pop() === name);
  }

  function resolveNode(nodesById, value) {
    return nodesById.get(typeof value === "string" ? value : value?.["@id"]) || value;
  }

  function identifier(item) {
    return typeof item === "string" ? item : item?.value || item?.["@id"];
  }

  function nodeDoi(node) {
    return list(node?.identifier).map(identifier).map(doiFrom).find(Boolean)
      || doiFrom(node?.doi) || list(node?.sameAs).map(doiFrom).find(Boolean) || "";
  }

  function nodeIsbn(node) {
    return isbnFrom([...list(node?.isbn), ...list(node?.identifier).map(identifier)]);
  }

  function nodeKeys(node) {
    const keys = [node.url, ...list(node.mainEntityOfPage).map(identifier)].map(documentKey).filter(Boolean);
    return keys.length ? keys : [documentKey(node["@id"])].filter(Boolean);
  }

  // The one node that matches the page or, failing that, the only node when it names no page.
  function nodeOfPage(candidates, sameWork) {
    const pageKey = documentKey(location.href);
    const matches = candidates.filter(node => sameWork(node) || nodeKeys(node).includes(pageKey));
    if (matches.length === 1) return matches[0];
    return candidates.length === 1 && !nodeKeys(candidates[0]).length ? candidates[0] : undefined;
  }

  function findArticle(candidates, doi) {
    const types = ["ScholarlyArticle", "Article", "NewsArticle", "MedicalScholarlyArticle", "TechArticle", "BlogPosting"];
    const sameDoi = node => Boolean(doi) && nodeDoi(node).toLowerCase() === doi.toLowerCase();
    const articles = candidates.filter(node => {
      if (!types.some(type => hasType(node, type))) return false;
      const otherDoi = nodeDoi(node);
      return !doi || !otherDoi || sameDoi(node);
    });
    return nodeOfPage(articles, sameDoi);
  }

  function findBook(candidates, isbn) {
    const edition = value => value?.length === 10 ? "978" + value.slice(0, 9) : value?.slice(0, 12);
    const sameIsbn = node => {
      const other = nodeIsbn(node);
      return Boolean(isbn && other && edition(isbn) === edition(other));
    };
    const books = candidates.filter(node => {
      if (!hasType(node, "Book") && !hasType(node, "Audiobook")) return false;
      const otherIsbn = nodeIsbn(node);
      return !isbn || !otherIsbn || sameIsbn(node);
    });
    return nodeOfPage(books, sameIsbn);
  }

  function publicationOf(work, nodesById) {
    const found = {};
    let container = work;
    for (let index = 0; index < 5 && container; index += 1) {
      if (hasType(container, "Periodical")) found.journal ||= container.name;
      found.volume ||= container.volumeNumber;
      found.issue ||= container.issueNumber;
      container = resolveNode(nodesById, list(container.isPartOf)[0]);
    }
    return found;
  }

  /* Book details written in the page by Google Books and Amazon */

  function readBookRows() {
    const rows = new Map();
    const selector = googleBooks ? "#metadata_content_table tr" : amazonProduct
      ? "#detailBullets_feature_div li, #productDetails_detailBullets_sections1 tr, #productDetails_techSpec_section_1 tr" : "";
    if (!selector) return rows;
    for (const row of document.querySelectorAll?.(selector) || []) {
      const cells = row.querySelectorAll?.("th, td") || [];
      const label = row.querySelector?.(".metadata_label, .a-text-bold") || cells[0];
      if (!label) continue;
      const value = row.querySelector?.(".metadata_value") || cells[1] || label.nextElementSibling;
      const key = clean(label.textContent).replace(/[\u200e\u200f]/gu, "").replace(/:\s*$/u, "").trim().toLowerCase();
      if (!rows.has(key)) rows.set(key, value);
    }
    return rows;
  }

  function rowValue(rows, ...keys) {
    return keys.map(key => clean(rows.get(key)?.textContent)).find(Boolean);
  }

  function readExplicitIsbn(rows) {
    return isbnFrom([
      ...list(tags.get("citation_isbn")), ...list(tags.get("prism.isbn")), ...list(tags.get("dc.identifier.isbn")),
      ...list(tags.get("dc.identifier")).filter(value => /^isbn\b/iu.test(value)),
      rowValue(rows, "isbn"), rowValue(rows, "isbn-13", "isbn 13"), rowValue(rows, "isbn-10", "isbn 10"),
    ]);
  }

  function describesBook(isbn) {
    if (first("citation_conference_title") || first("citation_journal_title")) return false;
    const type = first("dc.type", "dcterms.type", "og:type") || "";
    return Boolean(isbn) || /(?:^|[/#])(?:book|audiobook)$/iu.test(type);
  }

  function readAmazonContributors() {
    const authors = [];
    const editors = [];
    for (const contributor of document.querySelectorAll?.("#bylineInfo .author") || []) {
      const name = clean(contributor.querySelector?.("a.a-link-normal")?.textContent);
      if (!name) continue;
      const role = clean(contributor.querySelector?.(".contribution")?.textContent)
        .replace(/^[\s(]+|[\s),]+$/gu, "").toLowerCase();
      if (!role || /^(?:author|autore|auteur|autor)$/u.test(role)) authors.push(name);
      else if (/^(?:editor|a cura di|herausgeber|éditeur)$/u.test(role)) editors.push(name);
    }
    return { authors, editors };
  }

  /* Fields: for each one, the possible values in order of preference */

  function titleFields(work, publication, rows, isBook) {
    return {
      title: [first("citation_title", "dc.title", "dcterms.title"), work?.headline, work?.name,
        rowValue(rows, "title", "titolo", "titel", "titre"),
        isBook && amazonProduct && clean(document.querySelector?.("#productTitle")?.textContent), first("og:title")],
      journal: isBook ? [] : [first("citation_journal_title", "prism.publicationname"), publication.journal],
      booktitle: [first("citation_conference_title")],
    };
  }

  function positionFields(article, publication) {
    return {
      volume: [first("citation_volume", "prism.volume"), publication.volume],
      issue: [first("citation_issue", "prism.number", "prism.issueidentifier"), publication.issue],
      page_start: [first("citation_firstpage", "prism.startingpage"), article?.pageStart],
      page_end: [first("citation_lastpage", "prism.endingpage"), article?.pageEnd],
      pages: [first("citation_pages", "prism.pagerange"), article?.pagination],
      article_number: [first("citation_article_number", "prism.articlenumber"), article?.articleNumber],
    };
  }

  function identifierFields(work, book, doi, isbn) {
    const arxivId = first("citation_arxiv_id") || (
      page.hostname === "arxiv.org" && first("citation_title")
        ? page.pathname.match(/^\/abs\/((?:\d{4}\.\d{4,5}|[a-z.-]+\/\d{7})(?:v\d+)?)$/iu)?.[1]
        : undefined
    );
    return {
      doi: [doi, nodeDoi(work)],
      pmid: [first("citation_pmid")],
      pmcid: [first("citation_pmcid")],
      arxiv_id: [arxivId?.replace(/^arxiv:\s*/iu, "")],
      issn: [first("citation_issn", "prism.issn")],
      isbn: [isbnFrom([isbn, nodeIsbn(book)])],
    };
  }

  function publishingFields(work, book, nodesById, rows, isBook) {
    const publisher = resolveNode(nodesById, work?.publisher);
    const publisherRow = rowValue(rows, "publisher", "editore", "verlag");
    const publisherDate = publisherRow?.match(/(?:,\s*(\d{4})|\s*\(([^()]*\b\d{4}\b[^()]*)\))$/u);
    const preprintDate = /^(?:www\.)?(?:biorxiv|medrxiv)\.org$/u.test(page.hostname)
      ? first("citation_date") : undefined;
    return {
      publisher: [first("citation_publisher", "dc.publisher", "dcterms.publisher"),
        typeof publisher === "string" ? publisher : publisher?.name,
        publisherDate ? publisherRow.slice(0, publisherDate.index) : publisherRow],
      edition: isBook ? [first("citation_edition", "prism.edition"), book?.bookEdition,
        rowValue(rows, "edition", "edizione", "auflage", "edition")] : [],
      publication_date: [preprintDate, first("citation_publication_date", "citation_date", "prism.publicationdate", "dc.date"),
        work?.datePublished, first("article:published_time"),
        rowValue(rows, "publication date", "data di pubblicazione", "erscheinungstermin", "date de publication"),
        publisherDate?.[1] || publisherDate?.[2]],
    };
  }

  function firstUsableValues(fields) {
    const found = {};
    for (const [field, values] of Object.entries(fields)) {
      const value = values.find(item => (typeof item === "string" && item.trim()) || typeof item === "number");
      if (value) found[field] = clean(value);
    }
    return found;
  }

  function authorNames(work, nodesById, rows, amazonAuthors) {
    const structured = list(work?.author).map(value => resolveNode(nodesById, value))
      .map(node => clean(typeof node === "string" ? node : node?.name)).filter(Boolean);
    const declared = tags.get("citation_author") || tags.get("dc.creator") || tags.get("dcterms.creator");
    if (declared) return declared;
    if (structured.length) return structured;
    const row = googleBooks ? rowValue(rows, "author", "authors", "autore", "autori", "autor", "auteur") : "";
    return row ? row.split(/\s*;\s*/u) : amazonAuthors;
  }

  function entryKind(isBook, isArticle) {
    if (isBook) return { entry_type: "book", source_kind: "book_like" };
    if (first("citation_conference_title")) return { entry_type: "inproceedings", source_kind: "article_like" };
    if (isArticle || first("citation_title", "citation_doi")) return { entry_type: "article", source_kind: "article_like" };
    const now = new Date();
    return {
      entry_type: "online",
      source_kind: "webpage_like",
      site_name: first("og:site_name", "application-name") || page.hostname.replace(/^www\./u, ""),
      access_date: [
        now.getFullYear(), String(now.getMonth() + 1).padStart(2, "0"), String(now.getDate()).padStart(2, "0"),
      ].join("-"),
    };
  }
}

async function inspectPageMetadata(tab) {
  if (!tab?.id || !/^https?:\/\//i.test(tab.url || "")) {
    return { tabId: tab?.id ?? null, url: "", metadata: {} };
  }
  let results;
  try {
    results = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: collectBibliographicMetadata,
    });
  } catch (error) {
    throw new Error(userFacingPageError(error));
  }
  const result = results[0]?.result;
  const url = safeDisplayUrl(tab.url);
  if (result && result.documentUrl === tab.url) {
    return {
      tabId: tab.id, url,
      metadata: { ...result.metadata, url: result.articleUrl ? safeDisplayUrl(result.articleUrl) : url },
      declaredPdfUrls: result.declaredPdfUrls,
    };
  }
  return { tabId: tab.id, url, metadata: {} };
}

async function inspectActivePageMetadata(source) {
  const tab = await requireActiveSourceTab(source);
  return inspectPageMetadata(tab);
}
