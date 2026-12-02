var ORIGINAL_BUTTON_NODES = typeof WeakMap !== "undefined" ? new WeakMap() : null;

document.addEventListener("DOMContentLoaded", function () {
    if (document.documentElement.dataset.appInitialized === "true") {
        return;
    }
    document.documentElement.dataset.appInitialized = "true";

    initSidebarToggle();
    initPdfUploadPicker();
    initQuestionComposer();
    initSettingsPopover();
    initSuggestedPrompts();
    initCopyAnswerButtons();
    initServerErrorToasts();
    initBfcacheReset();
    scrollChatToLatest();
});

/**
 * Reusable non-intrusive toast notification helper.
 * Uses textContent strictly so user or server text can never inject HTML.
 */
function showToast(message, variant) {
    var container = document.getElementById("toast-container");
    if (!container || !message) {
        return;
    }

    var toast = document.createElement("div");
    var level = variant || "info";
    toast.className = "toast is-" + level;
    toast.setAttribute("role", "status");

    var textSpan = document.createElement("span");
    textSpan.textContent = message;

    var closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "toast-close";
    closeBtn.setAttribute("aria-label", "Dismiss notification");
    closeBtn.textContent = "\u00d7";

    function dismiss() {
        if (!toast.parentNode || toast.classList.contains("is-leaving")) {
            return;
        }
        toast.classList.add("is-leaving");
        window.setTimeout(function () {
            if (toast.parentNode) {
                toast.parentNode.removeChild(toast);
            }
        }, 200);
    }

    closeBtn.addEventListener("click", dismiss);
    toast.appendChild(textSpan);
    toast.appendChild(closeBtn);
    container.appendChild(toast);

    window.setTimeout(dismiss, 3400);
}

/**
 * Surface server-rendered upload/ask errors as a subtle toast notice on load.
 */
function initServerErrorToasts() {
    var errorBanner = document.querySelector('[data-error-banner="true"]');
    if (!errorBanner) {
        return;
    }
    var firstItem = errorBanner.querySelector("li, p");
    if (firstItem && firstItem.textContent.trim()) {
        showToast(firstItem.textContent.trim(), "error");
    }
}

/**
 * Reset stale submission/loading states when restored from browser back-forward cache (bfcache).
 */
function initBfcacheReset() {
    window.addEventListener("pageshow", function (event) {
        if (!event.persisted) {
            return;
        }

        resetFormSubmissionState("upload-form", "upload-submit-btn");
        resetFormSubmissionState("ask-form", "ask-submit-btn");

        var typingRow = document.getElementById("typing-indicator");
        if (typingRow) {
            typingRow.hidden = true;
        }
        var progressNote = document.getElementById("upload-progress-note");
        if (progressNote) {
            progressNote.hidden = true;
        }
    });
}

function resetFormSubmissionState(formId, buttonId) {
    var form = document.getElementById(formId);
    var button = document.getElementById(buttonId);

    if (form) {
        delete form.dataset.submitting;
    }
    if (button) {
        button.disabled = false;
        var savedNodes = ORIGINAL_BUTTON_NODES ? ORIGINAL_BUTTON_NODES.get(button) : null;
        if (savedNodes && savedNodes.length > 0) {
            while (button.firstChild) {
                button.removeChild(button.firstChild);
            }
            for (var i = 0; i < savedNodes.length; i++) {
                button.appendChild(savedNodes[i].cloneNode(true));
            }
        } else if (button.dataset.originalLabel) {
            while (button.firstChild) {
                button.removeChild(button.firstChild);
            }
            button.appendChild(document.createTextNode(button.dataset.originalLabel));
        }
    }
}

/**
 * Collapsible sidebar drawer for tablet/mobile viewports with keyboard focus and inert management.
 */
function initSidebarToggle() {
    var sidebar = document.getElementById("sidebar");
    var toggleBtn = document.getElementById("sidebar-toggle");
    var closeBtn = document.getElementById("sidebar-close");
    var backdrop = document.getElementById("sidebar-backdrop");

    if (!sidebar || !toggleBtn) {
        return;
    }

    var mobileQuery = window.matchMedia("(max-width: 820px)");

    function syncSidebarForViewport() {
        if (mobileQuery.matches) {
            var isOpen = sidebar.classList.contains("is-open");
            sidebar.inert = !isOpen;
            if (isOpen) {
                sidebar.removeAttribute("aria-hidden");
            } else {
                sidebar.setAttribute("aria-hidden", "true");
            }
        } else {
            sidebar.classList.remove("is-open");
            sidebar.inert = false;
            sidebar.removeAttribute("aria-hidden");
            if (backdrop) {
                backdrop.classList.remove("is-visible");
            }
            toggleBtn.setAttribute("aria-expanded", "false");
        }
    }

    function openSidebar() {
        sidebar.classList.add("is-open");
        sidebar.inert = false;
        sidebar.removeAttribute("aria-hidden");
        if (backdrop) {
            backdrop.classList.add("is-visible");
        }
        toggleBtn.setAttribute("aria-expanded", "true");

        var focusTarget = closeBtn || sidebar.querySelector("button, a[href]");
        if (focusTarget) {
            focusTarget.focus();
        }
    }

    function closeSidebar(restoreFocus) {
        sidebar.classList.remove("is-open");
        if (mobileQuery.matches) {
            sidebar.inert = true;
            sidebar.setAttribute("aria-hidden", "true");
        }
        if (backdrop) {
            backdrop.classList.remove("is-visible");
        }
        toggleBtn.setAttribute("aria-expanded", "false");

        if (restoreFocus) {
            toggleBtn.focus();
        }
    }

    syncSidebarForViewport();
    if (typeof mobileQuery.addEventListener === "function") {
        mobileQuery.addEventListener("change", syncSidebarForViewport);
    } else if (typeof mobileQuery.addListener === "function") {
        mobileQuery.addListener(syncSidebarForViewport);
    }

    toggleBtn.addEventListener("click", function () {
        if (sidebar.classList.contains("is-open")) {
            closeSidebar(true);
        } else {
            openSidebar();
        }
    });

    if (closeBtn) {
        closeBtn.addEventListener("click", function () {
            closeSidebar(true);
        });
    }
    if (backdrop) {
        backdrop.addEventListener("click", function () {
            closeSidebar(true);
        });
    }

    document.addEventListener("keydown", function (event) {
        if (event.key === "Escape" && sidebar.classList.contains("is-open")) {
            closeSidebar(true);
        }
    });
}

/**
 * Client-side PDF preview, DataTransfer per-file removal, validation warnings,
 * drag-and-drop, and loading state. Server-side validation remains authoritative.
 */
function initPdfUploadPicker() {
    var uploadForm = document.getElementById("upload-form");
    var fileInput = document.getElementById("pdfs");
    var dropzone = document.getElementById("pdf-dropzone");
    var previewList = document.getElementById("file-preview-list");
    var statusBox = document.getElementById("file-status");
    var uploadBtn = document.getElementById("upload-submit-btn");
    var progressNote = document.getElementById("upload-progress-note");

    if (!uploadForm || !fileInput || !previewList || !statusBox) {
        return;
    }

    var canUseDataTransfer = typeof DataTransfer !== "undefined";

    function formatSize(bytes) {
        if (bytes < 1024) {
            return bytes + " B";
        }
        var kb = bytes / 1024;
        if (kb < 1024) {
            return kb.toFixed(1) + " KB";
        }
        return (kb / 1024).toFixed(2) + " MB";
    }

    function removeFileAtIndex(removeIdx) {
        if (!canUseDataTransfer || !fileInput.files) {
            return;
        }
        var dt = new DataTransfer();
        for (var i = 0; i < fileInput.files.length; i++) {
            if (i !== removeIdx) {
                dt.items.add(fileInput.files[i]);
            }
        }
        fileInput.files = dt.files;
        renderSelectedFiles(fileInput.files, false);
    }

    function renderSelectedFiles(files, announceIssues) {
        while (previewList.firstChild) {
            previewList.removeChild(previewList.firstChild);
        }

        if (!files || files.length === 0) {
            statusBox.className = "file-status is-neutral";
            statusBox.textContent = "Select 2 to 3 PDF files to start a new chat.";
            return;
        }

        var invalidNames = [];
        var emptyNames = [];

        for (var i = 0; i < files.length; i++) {
            (function (idx, file) {
                var item = document.createElement("li");
                item.className = "file-preview-item";

                var leftWrap = document.createElement("div");
                leftWrap.className = "file-preview-left";

                var badgeSpan = document.createElement("span");
                badgeSpan.className = "file-type-tag";
                badgeSpan.textContent = file.name.toLowerCase().endsWith(".pdf") ? "PDF" : "FILE";

                var nameSpan = document.createElement("span");
                nameSpan.className = "file-preview-name";
                nameSpan.textContent = file.name;

                leftWrap.appendChild(badgeSpan);
                leftWrap.appendChild(nameSpan);

                var rightWrap = document.createElement("div");
                rightWrap.className = "file-preview-right";

                var sizeSpan = document.createElement("span");
                sizeSpan.className = "file-preview-size";
                sizeSpan.textContent = formatSize(file.size);
                rightWrap.appendChild(sizeSpan);

                if (canUseDataTransfer) {
                    var removeBtn = document.createElement("button");
                    removeBtn.type = "button";
                    removeBtn.className = "file-remove-btn";
                    removeBtn.setAttribute("aria-label", "Remove " + file.name);
                    removeBtn.title = "Remove file";
                    removeBtn.textContent = "\u00d7";
                    removeBtn.addEventListener("click", function () {
                        removeFileAtIndex(idx);
                    });
                    rightWrap.appendChild(removeBtn);
                }

                item.appendChild(leftWrap);
                item.appendChild(rightWrap);
                previewList.appendChild(item);

                if (!file.name.toLowerCase().endsWith(".pdf")) {
                    invalidNames.push(file.name);
                } else if (file.size === 0) {
                    emptyNames.push(file.name);
                }
            })(i, files[i]);
        }

        var warningMessage = null;
        if (invalidNames.length > 0) {
            warningMessage =
                "Unsupported file type detected (" +
                invalidNames.join(", ") +
                "). Only .pdf files are allowed.";
        } else if (emptyNames.length > 0) {
            warningMessage =
                "Empty file detected (" +
                emptyNames.join(", ") +
                "). Please choose non-empty PDFs.";
        } else if (files.length < 2) {
            warningMessage =
                "Please select at least 2 PDF files (currently " +
                files.length +
                " selected).";
        } else if (files.length > 3) {
            warningMessage =
                "Maximum 3 PDF files allowed at once (currently " +
                files.length +
                " selected).";
        }

        if (warningMessage) {
            statusBox.className = "file-status is-warning";
            statusBox.textContent = warningMessage;
            if (announceIssues) {
                showToast(warningMessage, "warning");
            }
        } else {
            statusBox.className = "file-status is-valid";
            statusBox.textContent =
                files.length + " PDF files selected and ready to upload.";
        }
    }

    fileInput.addEventListener("change", function () {
        renderSelectedFiles(fileInput.files, true);
    });

    if (dropzone) {
        ["dragenter", "dragover"].forEach(function (evtName) {
            dropzone.addEventListener(evtName, function (event) {
                event.preventDefault();
                event.stopPropagation();
                dropzone.classList.add("is-dragover");
            });
        });

        ["dragleave", "drop"].forEach(function (evtName) {
            dropzone.addEventListener(evtName, function (event) {
                event.preventDefault();
                event.stopPropagation();
                dropzone.classList.remove("is-dragover");
            });
        });

        dropzone.addEventListener("drop", function (event) {
            var droppedFiles = event.dataTransfer && event.dataTransfer.files;
            if (!droppedFiles || droppedFiles.length === 0) {
                return;
            }
            if (canUseDataTransfer) {
                var dt = new DataTransfer();
                for (var i = 0; i < droppedFiles.length; i++) {
                    dt.items.add(droppedFiles[i]);
                }
                fileInput.files = dt.files;
            }
            renderSelectedFiles(fileInput.files, true);
        });
    }

    uploadForm.addEventListener("submit", function (event) {
        if (uploadForm.dataset.submitting === "true") {
            event.preventDefault();
            return;
        }
        uploadForm.dataset.submitting = "true";
        if (uploadBtn) {
            setButtonLoading(uploadBtn, "Uploading & processing PDFs...");
        }
        if (progressNote) {
            progressNote.hidden = false;
        }
    });
}

/**
 * Search settings popover toggle inside the docked composer.
 */
function initSettingsPopover() {
    var toggleBtn = document.getElementById("settings-toggle-btn");
    var panel = document.getElementById("search-settings-panel");
    if (!toggleBtn || !panel) {
        return;
    }

    function closePanel(restoreFocus) {
        if (panel.hidden) {
            return;
        }
        panel.hidden = true;
        toggleBtn.setAttribute("aria-expanded", "false");
        if (restoreFocus) {
            toggleBtn.focus();
        }
    }

    toggleBtn.addEventListener("click", function (event) {
        event.stopPropagation();
        var nextOpen = panel.hidden;
        panel.hidden = !nextOpen;
        toggleBtn.setAttribute("aria-expanded", nextOpen ? "true" : "false");
    });

    document.addEventListener("click", function (event) {
        if (!panel.hidden && !panel.contains(event.target) && event.target !== toggleBtn) {
            closePanel(false);
        }
    });

    document.addEventListener("keydown", function (event) {
        if (event.key === "Escape" && !panel.hidden) {
            closePanel(true);
        }
    });
}

/**
 * Populate the question composer when a suggested empty-state prompt chip is clicked.
 */
function initSuggestedPrompts() {
    var chips = document.querySelectorAll(".suggestion-chip[data-prompt]");
    var textarea = document.getElementById("question");
    if (!chips.length || !textarea) {
        return;
    }

    chips.forEach(function (chip) {
        chip.addEventListener("click", function () {
            var promptText = chip.getAttribute("data-prompt") || "";
            if (!promptText) {
                return;
            }
            textarea.value = promptText;
            textarea.dispatchEvent(new Event("input", { bubbles: true }));
            textarea.focus();
            showToast("Prompt added — press Enter or click Ask Question.", "info");
        });
    });
}

/**
 * Copy assistant answer text cleanly with Clipboard API and textarea fallback.
 */
function initCopyAnswerButtons() {
    var copyButtons = document.querySelectorAll(".copy-answer-btn");
    if (!copyButtons.length) {
        return;
    }

    function fallbackCopy(text) {
        var helper = document.createElement("textarea");
        helper.value = text;
        helper.setAttribute("readonly", "");
        helper.style.position = "fixed";
        helper.style.opacity = "0";
        document.body.appendChild(helper);
        helper.select();
        var copied = false;
        try {
            copied = document.execCommand("copy");
        } catch (_err) {
            copied = false;
        }
        document.body.removeChild(helper);
        return copied;
    }

    function markCopied(btn) {
        var label = btn.querySelector(".copy-label");
        btn.classList.add("is-copied");
        if (label) {
            label.textContent = "Copied";
        }
        showToast("Answer copied to clipboard.", "success");
        window.setTimeout(function () {
            btn.classList.remove("is-copied");
            if (label) {
                label.textContent = "Copy Answer";
            }
        }, 1800);
    }

    copyButtons.forEach(function (btn) {
        btn.addEventListener("click", function () {
            var turn = btn.closest(".assistant-turn");
            var contentEl = turn ? turn.querySelector(".msg-content") : null;
            var answerText = contentEl ? contentEl.textContent.trim() : "";
            if (!answerText) {
                return;
            }

            if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
                navigator.clipboard.writeText(answerText).then(
                    function () {
                        markCopied(btn);
                    },
                    function () {
                        if (fallbackCopy(answerText)) {
                            markCopied(btn);
                        } else {
                            showToast("Unable to copy answer automatically.", "warning");
                        }
                    }
                );
            } else if (fallbackCopy(answerText)) {
                markCopied(btn);
            } else {
                showToast("Unable to copy answer automatically.", "warning");
            }
        });
    });
}

/**
 * Auto-expanding question textarea, Enter to submit / Shift+Enter newline,
 * typing indicator display, and double-submit prevention.
 */
function initQuestionComposer() {
    var askForm = document.getElementById("ask-form");
    var textarea = document.getElementById("question");
    var askBtn = document.getElementById("ask-submit-btn");
    var typingRow = document.getElementById("typing-indicator");
    var settingsPanel = document.getElementById("search-settings-panel");
    var settingsToggle = document.getElementById("settings-toggle-btn");

    if (!askForm || !textarea) {
        return;
    }

    function autoResize() {
        textarea.style.height = "auto";
        var nextHeight = Math.min(textarea.scrollHeight, 150);
        textarea.style.height = Math.max(36, nextHeight) + "px";
    }

    autoResize();
    textarea.addEventListener("input", autoResize);

    textarea.addEventListener("keydown", function (event) {
        if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
            event.preventDefault();
            if (textarea.value.trim().length > 0 && askForm.dataset.submitting !== "true") {
                if (typeof askForm.requestSubmit === "function") {
                    askForm.requestSubmit();
                } else {
                    askForm.submit();
                }
            }
        }
    });

    askForm.addEventListener("submit", function (event) {
        if (askForm.dataset.submitting === "true") {
            event.preventDefault();
            return;
        }
        if (textarea.value.trim().length === 0) {
            event.preventDefault();
            showToast("Please enter a question before submitting.", "warning");
            return;
        }
        if (settingsPanel && !settingsPanel.hidden) {
            settingsPanel.hidden = true;
            if (settingsToggle) {
                settingsToggle.setAttribute("aria-expanded", "false");
            }
        }
        askForm.dataset.submitting = "true";
        if (askBtn) {
            setButtonLoading(askBtn, "Verifying...");
        }
        if (typingRow) {
            typingRow.hidden = false;
            scrollChatToLatest();
        }
    });
}

/**
 * Scroll main workspace canvas to the bottom when inside an active conversation.
 */
function scrollChatToLatest() {
    var thread = document.getElementById("chat-thread");
    var scroller = document.getElementById("workspace-scroll");
    if (thread && scroller) {
        scroller.scrollTop = scroller.scrollHeight;
    }
}

/**
 * Replace button content safely with a spinner and loading label,
 * preserving original child nodes for bfcache restoration.
 */
function setButtonLoading(button, labelText) {
    if (!button.dataset.originalLabel) {
        button.dataset.originalLabel = button.textContent.trim();
    }
    if (ORIGINAL_BUTTON_NODES && !ORIGINAL_BUTTON_NODES.has(button)) {
        var clones = [];
        for (var i = 0; i < button.childNodes.length; i++) {
            clones.push(button.childNodes[i].cloneNode(true));
        }
        ORIGINAL_BUTTON_NODES.set(button, clones);
    }

    button.disabled = true;
    while (button.firstChild) {
        button.removeChild(button.firstChild);
    }

    var spinner = document.createElement("span");
    spinner.className = "spinner";
    spinner.setAttribute("aria-hidden", "true");

    var textNode = document.createTextNode(" " + labelText);
    button.appendChild(spinner);
    button.appendChild(textNode);
}
