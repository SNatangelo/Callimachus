/* The source form: tier, people and publication fields. */
function selectedTier() {
  return $("#tierAbstract").checked ? "abstract" : "fulltext";
}

function metadataFields(draft = currentMetadataDraft()) {
  const year = document.querySelector('[data-metadata="year"]');
  return MetadataFields.sanitizeMetadata(
    draft.metadata,
    "",
    !!year?.validity?.badInput,
    draft.metadataEditorState,
  );
}

function taskCaptureMetadata(
  draft = currentMetadataDraft(), page = activeBrowserPage, source = null, doiMismatch = page?.doiMismatch,
) {
  if (!formShowsCitation(page, doiMismatch)) {
    const metadata = metadataFields(draft);
    return source
      ? mergeMissingMetadata(metadata, sourceMetadataForPanel(source), draft.metadataEditorState)
      : metadata;
  }

  const rawMetadata = draft?.metadata || {};
  const editorState = {};
  const metadata = {};
  const editedFields = page.metadataEditedFields || new Set();
  for (const field of editedFields) {
    if (Object.hasOwn(rawMetadata, field)) metadata[field] = rawMetadata[field];
    if (Object.hasOwn(draft?.metadataEditorState || {}, field)) {
      editorState[field] = draft.metadataEditorState[field];
    }
  }
  const year = document.querySelector('[data-metadata="year"]');
  const sanitized = MetadataFields.sanitizeMetadata(
    metadata,
    "",
    editedFields.has("year") && !!year?.validity?.badInput,
    editorState,
  );
  if (!sanitized.authors.length) delete sanitized.authors;
  if (!sanitized.editors.length) delete sanitized.editors;
  if (doiMismatch) delete sanitized.doi;
  return sanitized;
}

function readPeople(role) {
  return [...document.querySelectorAll(`[data-person-group="${role}"] .person-row`)].map(row => {
    const item = {};
    for (const field of PERSON_FIELDS) {
      const value = row.querySelector(`[data-person-field="${field}"]`).value.trim();
      if (value) item[field] = value;
    }
    return item;
  }).filter(person => Object.keys(person).length);
}

function createPersonGroup(role, title) {
  const group = document.createElement("div");
  group.className = "person-group";
  group.dataset.personGroup = role;
  if (role === "editors") group.className += " person-group-editors";
  const heading = document.createElement("div");
  heading.className = "person-group-heading";
  const label = document.createElement("strong");
  label.textContent = title;
  const add = document.createElement("button");
  add.type = "button";
  add.className = "quiet person-add";
  add.textContent = "+";
  const addLabel = "Add " + (role === "authors" ? "author" : "editor");
  add.setAttribute("aria-label", addLabel);
  add.title = addLabel;
  add.addEventListener("click", () => {
    addPersonRow(role);
    if (isTaskPdfPage(activeBrowserPage)) trackOpenerMetadataFieldEdit(role, true);
  });
  heading.append(label, add);
  group.append(heading);
  return group;
}

function personForEditing(value) {
  let person = typeof value === "string" ? { name: value } : value;
  if (!person || typeof person !== "object" || Array.isArray(person)) person = {};
  else person = { ...person };
  if (!person.name) {
    const derived = [person.given, person.particle, person.family, person.suffix]
      .filter(item => typeof item === "string" && item.trim())
      .join(" ");
    person.name = typeof person.literal === "string" && person.literal.trim()
      ? person.literal
      : derived;
  }
  return person;
}

function createPersonDetails(roleLabel, person) {
  const details = document.createElement("details");
  details.className = "person-details";
  const summary = document.createElement("summary");
  summary.textContent = "▸";
  summary.setAttribute("aria-label", roleLabel + " name details");
  summary.title = roleLabel + " name details";
  details.addEventListener("toggle", () => { summary.textContent = details.open ? "▾" : "▸"; });
  const detailFields = document.createElement("div");
  detailFields.className = "person-detail-fields";
  details.append(summary, detailFields);
  for (const field of PERSON_FIELDS.filter(item => item !== "name")) {
    const label = document.createElement("label");
    label.className = "person-detail-field";
    label.textContent = MetadataFields.PERSON_LABELS[field];
    const input = document.createElement("input");
    input.placeholder = MetadataFields.PERSON_LABELS[field];
    input.setAttribute("aria-label", roleLabel + " " + MetadataFields.PERSON_LABELS[field]);
    input.dataset.personField = field;
    input.value = typeof person[field] === "string" ? person[field] : "";
    label.append(input);
    detailFields.append(label);
  }
  return details;
}

function addPersonRow(role, value = {}) {
  const group = document.querySelector(`[data-person-group="${role}"]`);
  const row = document.createElement("div");
  row.className = "person-row";
  row.dataset.person = role;
  const person = personForEditing(value);
  const roleLabel = role === "authors" ? "Author" : "Editor";
  const primary = document.createElement("div");
  primary.className = "person-primary";
  const nameInput = document.createElement("input");
  nameInput.dataset.personField = "name";
  nameInput.setAttribute("aria-label", roleLabel + " name");
  nameInput.value = typeof person.name === "string" ? person.name : "";
  primary.append(nameInput);
  row.append(primary);
  row.append(createPersonDetails(roleLabel, person));
  const remove = document.createElement("button");
  remove.type = "button";
  remove.className = "quiet person-remove";
  const removeLabel = "Remove " + (role === "authors" ? "author" : "editor");
  remove.textContent = "×";
  remove.setAttribute("aria-label", removeLabel);
  remove.title = removeLabel;
  remove.addEventListener("click", () => {
    row.remove();
    if (isTaskPdfPage(activeBrowserPage)) trackOpenerMetadataFieldEdit(role, true);
  });
  row.append(remove);
  group.append(row);
}

function appendMetadataField(container, field) {
  const wrapper = document.createElement("div");
  wrapper.className = "metadata-field";
  wrapper.dataset.metadataField = field;
  if (["title", "doi", "url", "journal", "booktitle", "publisher", "abstract", "note", "raw_entry"].includes(field)) {
    wrapper.className += " wide";
  }
  const label = document.createElement("label");
  label.textContent = MetadataFields.FIELD_LABELS[field] || field;
  let { control, customInput } = MetadataFields.createControl(document, field);
  if (field === "title") {
    const titleInput = document.createElement("textarea");
    titleInput.dataset.metadata = field;
    titleInput.setAttribute("aria-label", MetadataFields.FIELD_LABELS[field]);
    titleInput.rows = 2;
    control = titleInput;
  }
  control.id = "metadata-" + field;
  label.setAttribute("for", control.id);
  const editor = document.createElement("div");
  editor.className = "field-editor";
  editor.append(control);
  if (customInput) {
    customInput.id = "metadata-" + field + "-other";
    editor.append(customInput);
  }
  wrapper.append(label, editor);
  container.append(wrapper);
}

function showPublicationFields() {
  const type = MetadataFields.readValue(document, "entry_type");
  const fields = {
    book: ["publisher", "edition", "isbn", "pages"],
    inproceedings: ["booktitle", "pages"],
    online: ["site_name", "access_date", "url"],
  }[type] || ["journal", "volume", "issue", "pages"];
  const publication = $("#metadataPublicationFields");
  const extra = $("#metadata-details .metadata-grid");
  if (!extra) return;
  const visible = [...publication.children];
  for (const wrapper of visible) {
    if (!fields.includes(wrapper.dataset.metadataField)) extra.append(wrapper);
  }
  for (const field of fields) {
    const wrapper = extra.querySelector(`[data-metadata-field="${field}"]`);
    if (wrapper) publication.append(wrapper);
  }
}

function buildMetadataForm() {
  const advancedWasOpen = document.querySelector("#metadata-details")?.open || false;
  const container = $("#metadataFields");
  container.replaceChildren();
  for (const field of ["title", "entry_type", "year"]) appendMetadataField(container, field);
  const people = $("#peopleFields");
  people.replaceChildren();
  people.append(createPersonGroup("authors", "Authors"));
  addPersonRow("authors");

  const publication = $("#metadataPublicationFields");
  publication.replaceChildren();

  const extra = $("#metadataExtraFields");
  extra.replaceChildren();
  const details = document.createElement("details");
  details.id = "metadata-details";
  details.className = "metadata-details";
  details.open = advancedWasOpen;
  const summary = document.createElement("summary");
  summary.textContent = "Identifiers and other details";
  const content = document.createElement("div");
  content.className = "metadata-details-content";
  const editors = createPersonGroup("editors", "Editors");
  content.append(editors);
  const grid = document.createElement("div");
  grid.className = "metadata-grid";
  for (const field of [
    "journal", "volume", "issue", "pages", "doi", "url", "source_kind", "language", "subtitle",
    "journal_abbrev", "page_start", "page_end",
    "article_number", "publication_date", "booktitle", "publisher", "publisher_place", "edition",
    "series", "chapter", "website", "site_name", "access_date", "abstract", "note", "raw_entry",
    "pmid", "pmcid", "arxiv_id", "isbn", "issn", "container_title",
  ]) appendMetadataField(grid, field);
  content.append(grid);
  details.append(summary, content);
  extra.append(details);
  addPersonRow("editors");
  showPublicationFields();
}

function fillMetadata(metadata = {}, editorState = null) {
  buildMetadataForm();
  for (const field of ["year", ...TEXT_FIELDS]) {
    MetadataFields.setValue(document, field, metadata?.[field], editorState?.[field] || null);
  }
  fillPeople("authors", metadata?.authors);
  fillPeople("editors", metadata?.editors);
  showPublicationFields();
}

function fillPeople(role, value) {
  const group = document.querySelector(`[data-person-group="${role}"]`);
  group.querySelectorAll(".person-row").forEach(row => row.remove());
  const items = Array.isArray(value) ? value : typeof value === "string" && value ? [value] : [];
  for (const item of items) addPersonRow(role, item);
  if (!items.length) addPersonRow(role);
}
