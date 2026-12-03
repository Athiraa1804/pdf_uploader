(function () {
    "use strict";

    if (window.__documindInitialized) {
        return;
    }
    window.__documindInitialized = true;

    const MAX_FILES = 3;
    const MIN_FILES = 2;
    const MAX_TOTAL_BYTES = 25 * 1024 * 1024;
    const PENDING_PROMPT_KEY = "documind_pending_prompt";

    const sidebar = document.getElementById("sidebar");
    const sidebarToggle = document.getElementById("sidebar-toggle");
    const sidebarClose = document.getElementById("sidebar-close");
    const sidebarBackdrop = document.getElementById("sidebar-backdrop");

    const uploadForm = document.getElementById("upload-form");
    const fileInput = document.getElementById("pdfs");
    const appendInput = document.getElementById("pdfs-append");
    const dropZone = document.getElementById("drop-zone");
    const previewList = document.getElementById("file-preview-list");
    const sizeUsedEl = document.getElementById("upload-size-used");
    const fileStatusEl = document.getElementById("file-status");
    const uploadSubmitBtn = document.getElementById("upload-submit-btn");
    const uploadProgressNote = document.getElementById("upload-progress-note");

    const chatThread = document.getElementById("chat-thread");
    const typingIndicator = document.getElementById("typing-indicator");
    const askForm = document.getElementById("ask-form");
    const questionInput = document.getElementById("question");
    const askSubmitBtn = document.getElementById("ask-submit-btn");
    const settingsToggleBtn = document.getElementById("settings-toggle-btn");
    const settingsPanel = document.getElementById("search-settings-panel");

    const errorBanner = document.getElementById("error-banner");
    const toastContainer = document.getElementById("toast-container");
    let isSubmittingAsk = false;

    function showToast(message, isError) {
        if (!toastContainer || !message) {
            return;
        }
        const toast = document.createElement("div");
        toast.className = isError ? "toast toast-error" : "toast";
        toast.textContent = message;
        toastContainer.appendChild(toast);
        requestAnimationFrame(function () {
            toast.classList.add("show");
        });
        window.setTimeout(function () {
            toast.classList.remove("show");
            window.setTimeout(function () {
                toast.remove();
            }, 220);
        }, 2800);
    }

    function isMobileViewport() {
        return window.matchMedia("(max-width: 820px)").matches;
    }

    function syncSidebarAccessibility() {
        if (!sidebar) {
            return;
        }
        if (isMobileViewport()) {
            const isOpen = sidebar.classList.contains("open");
            sidebar.inert = !isOpen;
            if (sidebarToggle) {
                sidebarToggle.setAttribute("aria-expanded", isOpen ? "true" : "false");
            }
        } else {
            sidebar.classList.remove("open");
            if (sidebarBackdrop) {
                sidebarBackdrop.classList.remove("visible");
            }
            const isCollapsed = document.body.classList.contains("sidebar-collapsed");
            sidebar.inert = isCollapsed;
            if (sidebarToggle) {
                sidebarToggle.setAttribute("aria-expanded", isCollapsed ? "false" : "true");
            }
        }
    }

    function setMobileSidebarOpen(open) {
        if (!sidebar || !sidebarBackdrop) {
            return;
        }
        const wasOpen = sidebar.classList.contains("open");
        sidebar.classList.toggle("open", open);
        sidebarBackdrop.classList.toggle("visible", open);
        syncSidebarAccessibility();
        if (open && !wasOpen && sidebarClose) {
            sidebarClose.focus();
        } else if (!open && wasOpen && sidebarToggle) {
            sidebarToggle.focus();
        }
    }

    function initSidebar() {
        if (!sidebar || !sidebarToggle) {
            return;
        }

        const mobileMedia = window.matchMedia("(max-width: 820px)");
        syncSidebarAccessibility();
        if (mobileMedia.addEventListener) {
            mobileMedia.addEventListener("change", syncSidebarAccessibility);
        } else if (mobileMedia.addListener) {
            mobileMedia.addListener(syncSidebarAccessibility);
        }

        sidebarToggle.addEventListener("click", function () {
            if (isMobileViewport()) {
                const willOpen = !sidebar.classList.contains("open");
                setMobileSidebarOpen(willOpen);
            } else {
                const willCollapse = !document.body.classList.contains("sidebar-collapsed");
                document.body.classList.toggle("sidebar-collapsed", willCollapse);
                syncSidebarAccessibility();
            }
        });

        if (sidebarClose) {
            sidebarClose.addEventListener("click", function () {
                setMobileSidebarOpen(false);
            });
        }

        if (sidebarBackdrop) {
            sidebarBackdrop.addEventListener("click", function () {
                setMobileSidebarOpen(false);
            });
        }

        document.addEventListener("keydown", function (event) {
            if (event.key === "Escape" && sidebar.classList.contains("open")) {
                setMobileSidebarOpen(false);
            }
        });
    }

    function formatSizeUsed(bytes) {
        if (!bytes) {
            return "0.0 MB used";
        }
        if (bytes < 1024 * 1024) {
            const kb = Math.max(1, Math.round(bytes / 1024));
            return kb + " KB used";
        }
        return (bytes / (1024 * 1024)).toFixed(1) + " MB used";
    }

    function formatFileSize(bytes) {
        if (bytes < 1024 * 1024) {
            return Math.max(1, Math.round(bytes / 1024)) + " KB";
        }
        return (bytes / (1024 * 1024)).toFixed(1) + " MB";
    }

    function isPdfFile(file) {
        return file && file.name && file.name.toLowerCase().endsWith(".pdf");
    }

    function assignFilesToInput(filesArray) {
        if (!fileInput || typeof DataTransfer === "undefined") {
            return;
        }
        const dt = new DataTransfer();
        filesArray.forEach(function (file) {
            dt.items.add(file);
        });
        fileInput.files = dt.files;
    }

    function validateFileList(files) {
        if (!files || files.length === 0) {
            return { ok: false, state: "neutral", message: "Select 2–3 PDFs", totalBytes: 0 };
        }
        let totalBytes = 0;
        let hasInvalidType = false;
        for (let i = 0; i < files.length; i += 1) {
            totalBytes += files[i].size || 0;
            if (!isPdfFile(files[i])) {
                hasInvalidType = true;
            }
        }
        if (hasInvalidType) {
            return { ok: false, state: "error", message: "Only .pdf files allowed", totalBytes: totalBytes };
        }
        if (files.length < MIN_FILES) {
            return { ok: false, state: "warning", message: "Add 1 more PDF (min 2)", totalBytes: totalBytes };
        }
        if (files.length > MAX_FILES) {
            return { ok: false, state: "error", message: "Max 3 PDFs allowed", totalBytes: totalBytes };
        }
        if (totalBytes > MAX_TOTAL_BYTES) {
            return { ok: false, state: "error", message: "Exceeds 25 MB limit", totalBytes: totalBytes };
        }
        return {
            ok: true,
            state: "ready",
            message: "\u2713 " + files.length + " PDFs Ready",
            totalBytes: totalBytes
        };
    }

    function createEmptySlot(slotNumber) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "file-slot-empty";
        const label = document.createElement("span");
        const suffix = slotNumber <= MIN_FILES ? " (Required)" : " (Optional)";
        label.textContent = "+ Add PDF #" + slotNumber + suffix;
        btn.appendChild(label);
        btn.addEventListener("click", function () {
            const currentCount = fileInput && fileInput.files ? fileInput.files.length : 0;
            if (currentCount > 0 && appendInput) {
                appendInput.value = "";
                appendInput.click();
            } else if (fileInput) {
                fileInput.click();
            }
        });
        return btn;
    }

    function createFileSlotCard(file, index) {
        const validPdf = isPdfFile(file);
        const isExcess = index >= MAX_FILES;
        const isInvalid = !validPdf || isExcess;

        const card = document.createElement("div");
        card.className = isInvalid ? "file-slot-card is-invalid" : "file-slot-card";

        const badge = document.createElement("span");
        badge.className = "file-slot-badge";
        badge.textContent = !validPdf ? "ERR" : (isExcess ? "MAX" : "PDF");

        const info = document.createElement("div");
        info.className = "file-slot-info";

        const nameEl = document.createElement("div");
        nameEl.className = "file-slot-name";
        nameEl.title = file.name;
        nameEl.textContent = file.name;

        const sizeEl = document.createElement("div");
        sizeEl.className = "file-slot-size";
        let sizeText = formatFileSize(file.size || 0);
        if (!validPdf) {
            sizeText += " · Invalid type";
        } else if (isExcess) {
            sizeText += " · Over 3-PDF limit";
        }
        sizeEl.textContent = sizeText;

        info.appendChild(nameEl);
        info.appendChild(sizeEl);

        const removeBtn = document.createElement("button");
        removeBtn.type = "button";
        removeBtn.className = "file-remove-btn";
        removeBtn.setAttribute("aria-label", "Remove " + file.name);
        removeBtn.textContent = "\u00d7";
        removeBtn.addEventListener("click", function () {
            const remaining = Array.from(fileInput.files || []).filter(function (_, i) {
                return i !== index;
            });
            assignFilesToInput(remaining);
            renderUploadState();
        });

        card.appendChild(badge);
        card.appendChild(info);
        card.appendChild(removeBtn);
        return card;
    }

    function renderUploadState() {
        if (!fileInput || !previewList) {
            return;
        }
        const files = Array.from(fileInput.files || []);
        const status = validateFileList(files);

        if (sizeUsedEl) {
            sizeUsedEl.textContent = formatSizeUsed(status.totalBytes);
        }
        if (fileStatusEl) {
            fileStatusEl.textContent = status.message;
            fileStatusEl.className = "status-pill status-" + status.state;
        }

        const nodes = [];
        files.forEach(function (file, idx) {
            nodes.push(createFileSlotCard(file, idx));
        });
        for (let slot = files.length + 1; slot <= MAX_FILES; slot += 1) {
            nodes.push(createEmptySlot(slot));
        }
        previewList.replaceChildren.apply(previewList, nodes);
    }

    function mergeFiles(existingFiles, incomingFiles) {
        const merged = existingFiles.slice();
        for (let i = 0; i < incomingFiles.length; i += 1) {
            const nextFile = incomingFiles[i];
            const duplicate = merged.some(function (f) {
                return f.name === nextFile.name && f.size === nextFile.size;
            });
            if (!duplicate) {
                merged.push(nextFile);
            }
        }
        if (merged.length > MAX_FILES) {
            showToast("Maximum of 3 PDFs per workspace.", true);
        }
        return merged;
    }

    function initUploadWorkspace() {
        if (!uploadForm || !fileInput) {
            return;
        }

        uploadForm.noValidate = true;

        const existingEmptySlots = previewList ? previewList.querySelectorAll("[data-slot-action='pick']") : [];
        existingEmptySlots.forEach(function (btn) {
            btn.addEventListener("click", function () {
                fileInput.click();
            });
        });

        fileInput.addEventListener("change", function () {
            renderUploadState();
        });

        if (appendInput) {
            appendInput.addEventListener("change", function () {
                const current = Array.from(fileInput.files || []);
                const incoming = Array.from(appendInput.files || []);
                if (incoming.length > 0) {
                    assignFilesToInput(mergeFiles(current, incoming));
                    renderUploadState();
                }
            });
        }

        if (dropZone) {
            dropZone.addEventListener("keydown", function (event) {
                if (event.key === "Enter" || event.key === " ") {
                    event.preventDefault();
                    fileInput.click();
                }
            });

            ["dragenter", "dragover"].forEach(function (evtName) {
                dropZone.addEventListener(evtName, function (event) {
                    event.preventDefault();
                    dropZone.classList.add("drag-over");
                });
            });

            ["dragleave", "drop"].forEach(function (evtName) {
                dropZone.addEventListener(evtName, function (event) {
                    event.preventDefault();
                    dropZone.classList.remove("drag-over");
                });
            });

            dropZone.addEventListener("drop", function (event) {
                const dropped = Array.from((event.dataTransfer && event.dataTransfer.files) || []);
                if (dropped.length > 0) {
                    const current = Array.from(fileInput.files || []);
                    const next = current.length > 0
                        ? mergeFiles(current, dropped)
                        : dropped;
                    if (current.length === 0 && next.length > MAX_FILES) {
                        showToast("Maximum of 3 PDFs per workspace.", true);
                    }
                    assignFilesToInput(next);
                    renderUploadState();
                }
            });
        }

        uploadForm.addEventListener("submit", function (event) {
            const files = Array.from(fileInput.files || []);
            const check = validateFileList(files);
            if (!check.ok) {
                event.preventDefault();
                showToast(check.message, true);
                renderUploadState();
                return;
            }
            if (uploadSubmitBtn) {
                uploadSubmitBtn.disabled = true;
            }
            if (uploadProgressNote) {
                uploadProgressNote.hidden = false;
            }
        });

        const homeStarterCards = document.querySelectorAll(".home-starter-card[data-prompt]");
        homeStarterCards.forEach(function (card) {
            card.addEventListener("click", function () {
                const prompt = card.getAttribute("data-prompt") || "";
                try {
                    window.sessionStorage.setItem(PENDING_PROMPT_KEY, prompt);
                } catch (_) {
                    // Ignore storage errors in restricted contexts
                }
                showToast("Starter prompt queued — upload 2–3 PDFs to start.");
                if (dropZone) {
                    dropZone.focus();
                }
            });
        });

        renderUploadState();
    }

    function resizeTextarea(el) {
        if (!el) {
            return;
        }
        el.style.height = "auto";
        el.style.height = Math.min(el.scrollHeight, 180) + "px";
    }

    function initChatWorkspace() {
        if (chatThread) {
            chatThread.scrollTop = chatThread.scrollHeight;
        }

        if (questionInput) {
            try {
                const pendingPrompt = window.sessionStorage.getItem(PENDING_PROMPT_KEY);
                if (pendingPrompt && !questionInput.value.trim()) {
                    questionInput.value = pendingPrompt;
                    window.sessionStorage.removeItem(PENDING_PROMPT_KEY);
                }
            } catch (_) {
                // Ignore storage errors
            }

            resizeTextarea(questionInput);
            questionInput.addEventListener("input", function () {
                resizeTextarea(questionInput);
            });

            questionInput.addEventListener("keydown", function (event) {
                if (event.key === "Enter" && !event.shiftKey) {
                    event.preventDefault();
                    if (askForm && !isSubmittingAsk && questionInput.value.trim()) {
                        askForm.requestSubmit();
                    }
                }
            });
        }

        const chips = document.querySelectorAll(".suggestion-chip[data-prompt]");
        chips.forEach(function (chip) {
            chip.addEventListener("click", function () {
                if (!questionInput) {
                    return;
                }
                questionInput.value = chip.getAttribute("data-prompt") || "";
                resizeTextarea(questionInput);
                questionInput.focus();
            });
        });

        if (settingsToggleBtn && settingsPanel) {
            settingsToggleBtn.addEventListener("click", function (event) {
                event.stopPropagation();
                const isHidden = settingsPanel.hidden;
                settingsPanel.hidden = !isHidden;
                settingsToggleBtn.setAttribute("aria-expanded", isHidden ? "true" : "false");
            });

            document.addEventListener("click", function (event) {
                if (!settingsPanel.hidden && !settingsPanel.contains(event.target) && event.target !== settingsToggleBtn) {
                    settingsPanel.hidden = true;
                    settingsToggleBtn.setAttribute("aria-expanded", "false");
                }
            });

            document.addEventListener("keydown", function (event) {
                if (event.key === "Escape" && !settingsPanel.hidden) {
                    settingsPanel.hidden = true;
                    settingsToggleBtn.setAttribute("aria-expanded", "false");
                }
            });
        }

        if (askForm) {
            askForm.noValidate = true;

            askForm.addEventListener("submit", function (event) {
                if (isSubmittingAsk) {
                    event.preventDefault();
                    return;
                }
                if (questionInput && !questionInput.value.trim()) {
                    event.preventDefault();
                    showToast("Please enter a question first.", true);
                    questionInput.focus();
                    return;
                }
                isSubmittingAsk = true;
                if (askSubmitBtn) {
                    askSubmitBtn.disabled = true;
                }
                if (typingIndicator) {
                    typingIndicator.hidden = false;
                }
                if (chatThread) {
                    chatThread.scrollTop = chatThread.scrollHeight;
                }
            });
        }

        const copyButtons = document.querySelectorAll(".copy-answer-btn[data-copy-target]");
        copyButtons.forEach(function (btn) {
            btn.addEventListener("click", function () {
                const targetId = btn.getAttribute("data-copy-target");
                const targetEl = targetId ? document.getElementById(targetId) : null;
                if (!targetEl) {
                    return;
                }
                const text = targetEl.textContent || "";
                if (navigator.clipboard && navigator.clipboard.writeText) {
                    navigator.clipboard.writeText(text).then(function () {
                        showToast("Answer copied to clipboard.");
                    }).catch(function () {
                        showToast("Unable to copy automatically.", true);
                    });
                } else {
                    showToast("Clipboard unavailable in this browser.", true);
                }
            });
        });
    }

    window.addEventListener("pageshow", function () {
        isSubmittingAsk = false;
        if (uploadSubmitBtn) {
            uploadSubmitBtn.disabled = false;
        }
        if (uploadProgressNote) {
            uploadProgressNote.hidden = true;
        }
        if (askSubmitBtn) {
            askSubmitBtn.disabled = false;
        }
        if (typingIndicator) {
            typingIndicator.hidden = true;
        }
    });

    if (errorBanner) {
        const firstErr = errorBanner.querySelector("p");
        showToast(
            (firstErr && firstErr.textContent.trim()) || "Please check the highlighted workspace error.",
            true
        );
    }

    initSidebar();
    initUploadWorkspace();
    initChatWorkspace();
})();
