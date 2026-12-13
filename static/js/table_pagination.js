document.addEventListener("alpine:init", () => {
  Alpine.data("tablePagination", (rowCount, pageSize = 10) => ({
    currentPage: 1,
    pageSize,
    rowCount,

    get pageCount() {
      return Math.max(1, Math.ceil(this.rowCount / this.pageSize));
    },

    get startIndex() {
      return this.rowCount ? (this.currentPage - 1) * this.pageSize + 1 : 0;
    },

    get endIndex() {
      return Math.min(this.currentPage * this.pageSize, this.rowCount);
    },

    rowIsVisible(index) {
      return Math.floor(index / this.pageSize) + 1 === this.currentPage;
    },

    previousPage() {
      this.currentPage = Math.max(1, this.currentPage - 1);
    },

    nextPage() {
      this.currentPage = Math.min(this.pageCount, this.currentPage + 1);
    },

    init() {
      this.$el.addEventListener(
        "invalid",
        (event) => {
          const row = event.target.closest("[data-table-pagination-index]");
          if (!row) return;

          const rowPage =
            Math.floor(Number(row.dataset.tablePaginationIndex) / this.pageSize) +
            1;
          if (!Number.isInteger(rowPage) || rowPage === this.currentPage) return;

          event.preventDefault();
          this.currentPage = rowPage;
          this.$nextTick(() => {
            if (typeof event.target.reportValidity === "function") {
              event.target.reportValidity();
            }
          });
        },
        true,
      );
    },
  }));
});
